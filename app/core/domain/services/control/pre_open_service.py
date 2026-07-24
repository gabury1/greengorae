"""PRE_OPEN 존 판정 — 예열 블라스트 COOL(L)/HIGH + 완화 규칙. 순수 함수.

이 파일의 목적: 오픈 직전 예열(PRE_OPEN) 페이즈에서 한 존의 다음 desired 명령을
결정하는 순수 판정 규칙. 핵심 책임은 (1) 이미 완화됐으면 HOLD 유지, (2) 신선한
관측 2건이 모두 mid_c 이하면 완화(COOL(M)/AUTO계열)로 1회성 전환, (3) 그 외엔
저온 블라스트 COOL(L)/HIGH를 발행하는 것.
주요 협력자: ZoneControlState/DesiredCommand/ZoneFsmMode/ZoneObservation(도메인 모델),
zone_rule_service의 command_for_mode·fresh_pair·ZoneRuleConfig(같은 도메인 서비스 헬퍼).

스펙 §3(PRE_OPEN):
- 기본: COOL(L)/HIGH (고객 원문 "오픈 10분 전 최저기온으로 켜기")
- fresh 2회 모두 T ≤ M이면 COOL(M)/AUTO로 완화. 완화 후 PRE_OPEN 중 L 복귀 없음.
- 센서 stale이어도 예약 기동은 발행한다 (10분 유계 + OPEN FSM 인계로 위험 억제).
- fsm 필드는 OPEN 인계용: 블라스트 중이면 BOOST(L), 완화됐으면 HOLD(M).
"""

from datetime import datetime

from app.core.domain.models.control.enums.zone_fsm_mode import ZoneFsmMode
from app.core.domain.models.control.values.desired_command import DesiredCommand
from app.core.domain.models.control.values.zone_control_state import ZoneControlState
from app.core.domain.models.control.values.zone_observation import ZoneObservation
from app.core.domain.services.control.zone_rule_service import (
    ZoneRuleConfig,
    command_for_mode,
    fresh_pair,
)


def step_zone_pre_open(
    state: ZoneControlState,
    observations: list[ZoneObservation],
    now: datetime,
    config: ZoneRuleConfig,
) -> ZoneControlState:
    """PRE_OPEN phase의 존 1대 1틱 판정. 새 ZoneControlState 반환."""
    # 완화는 비가역(래칫): 한 번 relaxed면 남은 PRE_OPEN 내내 HOLD로 고정, L 블라스트로
    # 되돌아가지 않는다(스펙 §3 "완화 후 L 복귀 없음"). 그래서 재판정 없이 즉시 HOLD 반환.
    if state.pre_open_relaxed:
        return state.model_copy(
            update={
                "fsm": ZoneFsmMode.HOLD,
                "desired": command_for_mode(ZoneFsmMode.HOLD, config),
                "stale_halted": False,
            }
        )

    # 완화 조건: 신선한 관측 2건(fresh_pair)이 '둘 다' mid_c 이하일 때만. 하나라도 뜨겁거나
    # pair가 없으면(=stale/부족) 완화 안 함 → 안전측인 저온 블라스트로 떨어진다.
    pair = fresh_pair(observations, now, config)
    if pair is not None and all(o.temperature <= config.mid_c for o in pair):
        return state.model_copy(
            update={
                "pre_open_relaxed": True,
                "fsm": ZoneFsmMode.HOLD,
                "desired": command_for_mode(ZoneFsmMode.HOLD, config),
                "stale_halted": False,
            }
        )

    # 기본/폴백 경로: 예열 저온 블라스트. int(round(low_c))는 에어컨 setpoint가 정수라
    # 실수 low_c를 반올림. stale이어도 여기 도달 → 예약 기동은 무조건 발행(스펙 §3),
    # 그래서 stale_halted=False로 정지 플래그를 명시적으로 내린다.
    blast = DesiredCommand(
        power=True,
        mode="COOL",
        temp=int(round(config.low_c)),
        fan="HIGH",
    )
    return state.model_copy(update={"fsm": ZoneFsmMode.BOOST, "desired": blast, "stale_halted": False})
