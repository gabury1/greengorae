#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Service   [폴더: domain/services]
# 왜 이 레이어인가: CLOSED 주방 존의 상태전이(IDLE/COOLING/VENTING FSM)를 순수 함수로 '판정'만 한다.
#   입력(상태·관측·now·config)만 받아 (새 상태, 발행 명령|None)을 반환할 뿐 I/O·발행·시간읽기를 스스로 하지 않는다.
#   now·config를 인자로 주입받아 부작용이 없으므로 규칙을 테스트로 고정할 수 있는 비즈니스 규칙의 핵이다.
# 의존 규칙: domain은 아무것도 바깥에서 import하지 않는다(같은 domain 계층끼리만 허용, ports/adapters/framework 금지).
# 경계 점검: ✅ import는 dataclasses·datetime(stdlib) + domain.models.rule_control + domain.services.zone_rule_control 뿐.
#   인프라·포트·fastapi·pydantic 세션 등 바깥 의존 0. model_copy는 도메인 모델(KitchenControlState) 자신의 메서드라 경계 위반 아님.
#═══════════════════════════════════════════════════════
"""CLOSED 주방 FSM — IDLE/COOLING/VENTING. 순수 함수.

목적: CLOSED phase에서 주방 존 에어컨을 과열 냉각→코일 건조 송풍→정지 순환으로 몰아가는
비즈니스 규칙을 한 틱씩 판정한다(부작용 없음, 실제 IR 발행은 상위 usecase 담당).
핵심 책임: (1) 관측 온도쌍으로 임계값(28/25) 판정, (2) FSM 상태전이 계산, (3) 각 전이에 맞는 DesiredCommand 산출.
주요 협력자: domain.models.rule_control(DesiredCommand·KitchenControlState·KitchenFsmPhase·ZoneObservation),
domain.services.zone_rule_control(신선도 분류 classify_freshness·fresh_pair, ZoneRuleConfig).
외부 포트/인프라와의 접촉은 전혀 없고, now·config는 호출자가 주입한다.

스펙 §5·§6(주방 stale).
- IDLE --(fresh2 T≥28)--> COOLING(COOL 22/HIGH)
- COOLING --(fresh2 T≤25)--> VENTING(FAN/AUTO, 30분 타이머)
- VENTING --(타이머 만료)--> IDLE(OFF). 재과열 fresh2 T≥28 → COOLING 복귀.
- VENTING 목적은 실내 제습이 아니라 증발기 코일 건조(냄새·곰팡이 저감).
- 28/25는 과학적 식재료 기준이 아니라 매장 요구 기반 운영 임계값.

반환 계약: (새 상태, 발행할 명령 | None). None이면 이 틱에 발행 없음 —
동일 desired 유지 중 재발행은 usecase의 30분 재단언이 담당한다.
"""
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.core.domain.models.rule_control import (
    DesiredCommand,
    KitchenControlState,
    KitchenFsmPhase,
    ZoneObservation,
)
from app.core.domain.services.zone_rule_control import (
    Freshness,
    ZoneRuleConfig,
    classify_freshness,
    fresh_pair,
)


@dataclass(frozen=True)
class KitchenRuleConfig:
    trigger_c: float = 28.0   # 감시 발동 온도
    stop_c: float = 25.0      # 냉각 완료 → 송풍 전환 온도
    target_c: float = 22.0    # 냉각 목표 (고객 명시 요구: 22°C 강풍)
    vent_seconds: int = 1800  # 코일 건조 송풍 시간
    high_c: float = 24.0      # stale 해제용 보수 온도 (policy H)


_OFF = DesiredCommand(power=False)


def _cool_command(config: KitchenRuleConfig) -> DesiredCommand:
    # 공격적 냉각: 목표온도 강풍. temp은 정수 계약이라 반올림.
    return DesiredCommand(power=True, mode="COOL", temp=int(round(config.target_c)), fan="HIGH")


def _vent_command() -> DesiredCommand:
    # 냉방 아닌 순수 송풍(코일 건조). 온도 무의미 → 지정 안 함.
    return DesiredCommand(power=True, mode="FAN", fan="AUTO")


def _release_command(config: KitchenRuleConfig) -> DesiredCommand:
    # stale 진입 시 22/HIGH 방치를 막는 1회 보수 명령(H온도·AUTO).
    return DesiredCommand(power=True, mode="COOL", temp=int(round(config.high_c)), fan="AUTO")


def step_kitchen_closed(
    state: KitchenControlState,
    observations: list[ZoneObservation],
    now: datetime,
    config: KitchenRuleConfig,
    zone_config: ZoneRuleConfig,
) -> tuple[KitchenControlState, DesiredCommand | None]:
    """CLOSED phase 주방 존 1틱 판정. (새 상태, 발행 명령 | None)."""
    # 타이머 비교(venting_until)가 naive/aware 혼용으로 깨지지 않도록 aware 강제 — 조용한 오판 대신 즉시 실패.
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    freshness = classify_freshness(observations, now, zone_config)
    pair = fresh_pair(observations, now, zone_config)

    # 판정은 신선한 관측쌍 둘 다가 임계 조건을 만족할 때만 성립(단일 센서 튐 방지).
    def both_at_least(threshold: float) -> bool:
        return pair is not None and all(o.temperature >= threshold for o in pair)

    def both_at_most(threshold: float) -> bool:
        return pair is not None and all(o.temperature <= threshold for o in pair)

    if state.phase is KitchenFsmPhase.VENTING:
        # 재과열은 코일 건조보다 우선 — 진행 중 송풍 타이머를 버리고 즉시 냉각 복귀.
        if both_at_least(config.trigger_c):
            return (
                state.model_copy(
                    update={
                        "phase": KitchenFsmPhase.COOLING,
                        "venting_until": None,
                        "stale_halted": False,
                    }
                ),
                _cool_command(config),
            )
        # 타이머는 stale이어도 저장값까지 수행 후 OFF (스펙 §6)
        if state.venting_until is not None and now >= state.venting_until:
            return (
                state.model_copy(
                    update={
                        "phase": KitchenFsmPhase.IDLE,
                        "venting_until": None,
                        "stale_halted": False,
                    }
                ),
                _OFF,
            )
        return state, None

    if state.phase is KitchenFsmPhase.COOLING:
        if freshness is Freshness.STALE:
            # 이미 1회 해제(H) 후면 재발행 없이 정지 유지 — 무한 재단언 방지.
            if state.stale_halted:
                return state, None
            # fresh→stale 전환: 공격 냉방(22/HIGH) 방치 방지 — H로 1회 해제 후 정지
            return state.model_copy(update={"stale_halted": True}), _release_command(config)
        if state.stale_halted:
            # 해제 상태에서는 완전한 fresh_pair가 돌아와야만 냉각 로직 복구(부분 신선도로 성급 복귀 금지).
            if freshness is not Freshness.FRESH_PAIR:
                return state, None  # 복구 보류
            # 복구: 이전 COOLING 기준으로 종료 조건 재판정
            if both_at_most(config.stop_c):
                return (
                    state.model_copy(
                        update={
                            "phase": KitchenFsmPhase.VENTING,
                            "venting_until": now + timedelta(seconds=config.vent_seconds),
                            "stale_halted": False,
                        }
                    ),
                    _vent_command(),
                )
            return state.model_copy(update={"stale_halted": False}), _cool_command(config)
        # 정상 냉각 중 stop_c 도달 → 송풍 전환(30분 코일 건조 타이머 시작).
        if both_at_most(config.stop_c):
            return (
                state.model_copy(
                    update={
                        "phase": KitchenFsmPhase.VENTING,
                        "venting_until": now + timedelta(seconds=config.vent_seconds),
                    }
                ),
                _vent_command(),
            )
        return state, None

    # IDLE
    if freshness is Freshness.STALE:
        return state, None  # stale 중 새 냉방 시작 금지
    if both_at_least(config.trigger_c):
        return (
            state.model_copy(update={"phase": KitchenFsmPhase.COOLING, "stale_halted": False}),
            _cool_command(config),
        )
    return state, None
