"""PRE_OPEN 존 판정 — 예열 블라스트 COOL(L)/HIGH + 완화 규칙. 순수 함수.

스펙 §3(PRE_OPEN):
- 기본: COOL(L)/HIGH (고객 원문 "오픈 10분 전 최저기온으로 켜기")
- fresh 2회 모두 T ≤ M이면 COOL(M)/AUTO로 완화. 완화 후 PRE_OPEN 중 L 복귀 없음.
- 센서 stale이어도 예약 기동은 발행한다 (10분 유계 + OPEN FSM 인계로 위험 억제).
- fsm 필드는 OPEN 인계용: 블라스트 중이면 BOOST(L), 완화됐으면 HOLD(M).
"""
from datetime import datetime

from app.core.domain.models.rule_control import (
    DesiredCommand,
    ZoneControlState,
    ZoneFsmMode,
    ZoneObservation,
)
from app.core.domain.services.zone_rule_control import (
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
    if state.pre_open_relaxed:
        return state.model_copy(
            update={
                "fsm": ZoneFsmMode.HOLD,
                "desired": command_for_mode(ZoneFsmMode.HOLD, config),
                "stale_halted": False,
            }
        )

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

    blast = DesiredCommand(
        power=True, mode="COOL", temp=int(round(config.low_c)), fan="HIGH"
    )
    return state.model_copy(
        update={"fsm": ZoneFsmMode.BOOST, "desired": blast, "stale_halted": False}
    )
