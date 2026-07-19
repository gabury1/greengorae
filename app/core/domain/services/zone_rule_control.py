#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Service   [폴더: domain/services]
# 왜 이 레이어인가: OPEN 존 FSM(HOLD/BOOST/ECO)의 순수 비즈니스 규칙만 담는다.
#   모든 함수가 now·관측·상태·config를 인자로 받아 다음 상태/명령을 '판정'만 하고
#   DB/MQTT/시간(datetime.now)·프레임워크를 전혀 건드리지 않는다(부작용 0, 시간은 인자).
#   냉방 전이 규칙이 사는 곳이라 테스트로 고정 가능한 도메인 서비스가 맞다.
# 의존 규칙: domain은 아무것도 import 안 함(안쪽 핵). ports·application·adapters 참조 금지.
# 경계 점검: ✅ import는 표준 라이브러리(dataclasses·datetime·enum)와 같은 도메인의
#   models.rule_control(DesiredCommand/ZoneControlState/ZoneFsmMode/ZoneObservation)뿐 —
#   인프라·포트·유스케이스·fastapi/sqlalchemy 참조 0. datetime은 전부 파라미터로 주입.
#═══════════════════════════════════════════════════════
"""OPEN 존 FSM — HOLD/BOOST/ECO + fresh 2회 판정 + stale fail-safe. 순수 함수.

스펙 §4·§6. 모든 함수는 now·관측·상태를 인자로 받고 DB/MQTT를 모른다.

목적: 존 1대의 한 제어 틱을 순수 함수로 판정 — 관측 신선도 분류 → FSM 전이 →
IR 절대 명령(DesiredCommand) 산출. 발행 여부·DB 저장은 상위 유스케이스 몫.
핵심책임: (1) 신선도 분류(FRESH_PAIR/PARTIAL/STALE), (2) fresh 관측쌍 탐색,
(3) 온도·습도 기반 모드 전이, (4) stale fail-safe로 안전 명령 유지.
주요 협력자: domain.models.rule_control의 값객체들(입출력 계약)만 사용.
외부 시스템·포트는 일절 모름 — 호출처(usecase)가 관측 주입·명령 발행을 담당.

전이표 (모두 fresh 2회 필요):
  HOLD → BOOST : T ≥ M+deadband
  HOLD → ECO   : T ≤ M−deadband 그리고 (RH gate 통과 또는 T < L 과냉)
  BOOST → HOLD : T ≤ M
  BOOST → ECO  : T < L (과냉 직행 — 유일한 2단계 점프)
  ECO → HOLD   : T ≥ M, 또는 (T ≥ L 이고 RH ≥ gate)
  ECO 유지     : T < L이면 RH 무관 (과냉 방지 > 습도)

stale fail-safe:
  BOOST 중 stale → COOL(H) 1회 후 정지 (아는 마지막 공격 명령만 보수적으로 해제)
  HOLD/ECO 중 stale → 명령 변경 없이 정지 (M/H는 안전한 온도)
  복구: fresh 2회 확보 → HOLD 재진입
"""
from dataclasses import dataclass
from datetime import datetime
from enum import Enum

from app.core.domain.models.rule_control import (
    DesiredCommand,
    ZoneControlState,
    ZoneFsmMode,
    ZoneObservation,
)


@dataclass(frozen=True)
class ZoneRuleConfig:
    """존 FSM 파라미터. L/M/H는 policy min/default/max_target_temp."""

    low_c: float
    mid_c: float
    high_c: float
    deadband_c: float = 0.5
    rh_gate_pct: float = 65.0
    stale_seconds: int = 600
    obs_min_gap_seconds: int = 60
    obs_max_gap_seconds: int = 600


class Freshness(str, Enum):
    FRESH_PAIR = "FRESH_PAIR"  # 유효 관측쌍 확보 — 전이 가능
    PARTIAL = "PARTIAL"        # 최신은 fresh지만 쌍 미충족 — 전이 보류
    STALE = "STALE"            # 최신 관측이 없거나 오래됨 — fail-safe


_FUTURE_SKEW_TOLERANCE_SECONDS = 30  # clock skew 허용치 — 초과 미래 관측은 무효 (P0-5)


def _valid_temperature_obs(
    observations: list[ZoneObservation],
    now: datetime,
) -> list[ZoneObservation]:
    """temperature 있고 미래가 아닌 관측만, 최신순 정렬.

    measured_at이 now보다 30초 이상 미래면 clock skew·오류 timestamp로 보고 버린다 —
    미래 관측을 fresh로 믿으면 잘못된 냉방이 장기간 유지될 수 있다.
    """
    valid = [
        o for o in observations
        if o.temperature is not None
        and (o.measured_at - now).total_seconds() <= _FUTURE_SKEW_TOLERANCE_SECONDS
    ]
    return sorted(valid, key=lambda o: o.measured_at, reverse=True)


def classify_freshness(
    observations: list[ZoneObservation],
    now: datetime,
    config: ZoneRuleConfig,
) -> Freshness:
    """관측 목록의 신선도 분류. 스펙 §6.

    - STALE: 유효 관측 없음 또는 최신이 stale_seconds 초과
    - FRESH_PAIR: 최신 + "60~600초 이전인 가장 최근 관측" 쌍이 존재 (둘 다 fresh)
    - PARTIAL: 그 외 (최신은 fresh)

    쌍 선택은 '최신 2개 고정'이 아니라 탐색이다 — 파일럿 센서는 30초 주기로 보고하므로
    최신 2개 고정이면 간격이 항상 60초 미만이라 영원히 PARTIAL(FSM 동결)이 된다.
    """
    return (
        Freshness.FRESH_PAIR
        if _find_pair(observations, now, config) is not None
        else _classify_without_pair(observations, now, config)
    )


def _classify_without_pair(
    observations: list[ZoneObservation],
    now: datetime,
    config: ZoneRuleConfig,
) -> Freshness:
    ordered = _valid_temperature_obs(observations, now)
    if not ordered:
        return Freshness.STALE
    latest = ordered[0]
    # 최신 관측조차 stale_seconds 넘게 묵으면 전체 STALE — fail-safe 진입 신호.
    if (now - latest.measured_at).total_seconds() >= config.stale_seconds:
        return Freshness.STALE
    return Freshness.PARTIAL


def _find_pair(
    observations: list[ZoneObservation],
    now: datetime,
    config: ZoneRuleConfig,
) -> tuple[ZoneObservation, ZoneObservation] | None:
    """(최신 fresh 관측, 그보다 60~600초 이전인 가장 최근 fresh 관측) 탐색."""
    ordered = _valid_temperature_obs(observations, now)
    if not ordered:
        return None
    latest = ordered[0]
    if (now - latest.measured_at).total_seconds() >= config.stale_seconds:
        return None
    for candidate in ordered[1:]:
        if (now - candidate.measured_at).total_seconds() >= config.stale_seconds:
            break  # 최신순 정렬이라 이후는 전부 stale
        gap = (latest.measured_at - candidate.measured_at).total_seconds()
        if gap > config.obs_max_gap_seconds:
            break  # 최신순이라 gap은 단조 증가 — 더 뒤져봤자 전부 max 초과
        # min_gap 미달이면 '거의 동시각' 중복 보고라 판정 근거로 못 씀 → 더 과거 후보 탐색.
        if gap >= config.obs_min_gap_seconds:
            return latest, candidate
    return None


def fresh_pair(
    observations: list[ZoneObservation],
    now: datetime,
    config: ZoneRuleConfig,
) -> tuple[ZoneObservation, ZoneObservation] | None:
    """FRESH_PAIR일 때 (최신, 60~600초 이전 최근) 관측쌍. 아니면 None."""
    return _find_pair(observations, now, config)


def command_for_mode(mode: ZoneFsmMode, config: ZoneRuleConfig) -> DesiredCommand:
    """FSM 상태 → IR 절대 상태. OPEN은 COOL-only, fan=AUTO 고정 (습도 계약)."""
    temp_by_mode = {
        ZoneFsmMode.HOLD: config.mid_c,
        ZoneFsmMode.BOOST: config.low_c,
        ZoneFsmMode.ECO: config.high_c,
    }
    return DesiredCommand(
        power=True, mode="COOL", temp=int(round(temp_by_mode[mode])), fan="AUTO"
    )


def _both(pair: tuple[ZoneObservation, ZoneObservation], predicate) -> bool:
    # fresh 2회 요구를 한 줄로 — 두 관측 모두 조건 충족해야 참(단발 튐 노이즈 차단).
    return predicate(pair[0]) and predicate(pair[1])


def _rh_gate_passes(
    pair: tuple[ZoneObservation, ZoneObservation], config: ZoneRuleConfig
) -> bool:
    """soft ECO 허용 조건: 두 관측 모두 유효 RH < gate. RH 미상은 불통과."""
    return _both(
        pair, lambda o: o.humidity is not None and o.humidity < config.rh_gate_pct
    )


def _rh_high(pair: tuple[ZoneObservation, ZoneObservation], config: ZoneRuleConfig) -> bool:
    """ECO→HOLD 습도 복귀 조건: 두 관측 모두 유효 RH ≥ gate."""
    return _both(
        pair, lambda o: o.humidity is not None and o.humidity >= config.rh_gate_pct
    )


def _next_mode(
    mode: ZoneFsmMode,
    pair: tuple[ZoneObservation, ZoneObservation],
    config: ZoneRuleConfig,
) -> ZoneFsmMode:
    low, mid, db = config.low_c, config.mid_c, config.deadband_c
    overcool = _both(pair, lambda o: o.temperature < low)  # 과냉 — 모든 분기서 최우선 안전조건

    if mode is ZoneFsmMode.HOLD:
        if _both(pair, lambda o: o.temperature >= mid + db):
            return ZoneFsmMode.BOOST
        if _both(pair, lambda o: o.temperature <= mid - db):
            # 냉방 완화 진입은 과냉이거나 습도 낮을 때만 — 습한데 ECO 가면 눅눅해짐.
            if overcool or _rh_gate_passes(pair, config):
                return ZoneFsmMode.ECO
        return ZoneFsmMode.HOLD

    if mode is ZoneFsmMode.BOOST:
        if overcool:
            return ZoneFsmMode.ECO  # 과냉 직행 — 유일한 2단계 점프(BOOST→ECO)
        if _both(pair, lambda o: o.temperature <= mid):
            return ZoneFsmMode.HOLD
        return ZoneFsmMode.BOOST

    # ECO
    if overcool:
        return ZoneFsmMode.ECO  # 과냉 방지 > 습도 — RH 무관하게 ECO 유지
    if _both(pair, lambda o: o.temperature >= mid):
        return ZoneFsmMode.HOLD
    # T가 L~M 구간이라도 습해지면 HOLD로 복귀해 제습 우선(과냉 아닐 때만).
    if _rh_high(pair, config) and _both(pair, lambda o: o.temperature >= low):
        return ZoneFsmMode.HOLD  # 습도 복귀
    return ZoneFsmMode.ECO


def step_zone_open(
    state: ZoneControlState,
    observations: list[ZoneObservation],
    now: datetime,
    config: ZoneRuleConfig,
) -> ZoneControlState:
    """OPEN phase의 존 1대 1틱 판정. 새 ZoneControlState를 반환(입력 불변).

    desired가 이전과 달라졌는지는 호출처(usecase)가 비교해 발행을 결정한다.
    """
    freshness = classify_freshness(observations, now, config)

    # 콜드스타트 (스펙 §4): desired 없음 → 관측과 무관하게 COOL(M)/AUTO 1회 → HOLD.
    # 다음 틱부터 전이 허용. 재시작 직후 hot pair가 곧바로 BOOST(L)를 쏘는 것 방지 (P0-4).
    if state.desired is None:
        return state.model_copy(
            update={
                "fsm": ZoneFsmMode.HOLD,
                "desired": command_for_mode(ZoneFsmMode.HOLD, config),
                "stale_halted": freshness is Freshness.STALE,
            }
        )

    if freshness is Freshness.STALE:
        if state.stale_halted:
            return state  # 이미 정지 — 변화 없음 (중복 발행 방지)
        if state.fsm is ZoneFsmMode.BOOST:
            # 공격 냉방(L) 방치가 침묵보다 위험 → H로 1회 해제 후 정지.
            # ECO 명령이 곧 high_c(H) — 아는 마지막 상태를 보수적으로 완화.
            return state.model_copy(
                update={
                    "stale_halted": True,
                    "desired": command_for_mode(ZoneFsmMode.ECO, config),
                }
            )
        # HOLD/ECO는 이미 안전 온도(M/H) → 명령 안 바꾸고 정지 플래그만 세움.
        return state.model_copy(update={"stale_halted": True})

    if state.stale_halted:
        if freshness is Freshness.FRESH_PAIR:
            # 복구: HOLD 재진입, 다음 틱부터 전이 허용 (콜드스타트와 동일 보수 원칙)
            return state.model_copy(
                update={
                    "stale_halted": False,
                    "fsm": ZoneFsmMode.HOLD,
                    "desired": command_for_mode(ZoneFsmMode.HOLD, config),
                }
            )
        return state  # PARTIAL — 쌍 미확보라 복구 보류(반쪽 신호로 재개 안 함)

    if freshness is Freshness.PARTIAL:
        # 전이 보류 — 현 모드 명령 유지 (fresh 2회 안 되면 상태 안 바꿈)
        return state.model_copy(update={"desired": command_for_mode(state.fsm, config)})

    pair = fresh_pair(observations, now, config)
    assert pair is not None  # FRESH_PAIR 분기라 항상 non-None — 정적 계약 표명
    new_mode = _next_mode(state.fsm, pair, config)
    return state.model_copy(
        update={"fsm": new_mode, "desired": command_for_mode(new_mode, config)}
    )
