"""CLOSED 주방 FSM — IDLE/COOLING/VENTING. 순수 함수.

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
    return DesiredCommand(power=True, mode="COOL", temp=int(round(config.target_c)), fan="HIGH")


def _vent_command() -> DesiredCommand:
    return DesiredCommand(power=True, mode="FAN", fan="AUTO")


def _release_command(config: KitchenRuleConfig) -> DesiredCommand:
    return DesiredCommand(power=True, mode="COOL", temp=int(round(config.high_c)), fan="AUTO")


def step_kitchen_closed(
    state: KitchenControlState,
    observations: list[ZoneObservation],
    now: datetime,
    config: KitchenRuleConfig,
    zone_config: ZoneRuleConfig,
) -> tuple[KitchenControlState, DesiredCommand | None]:
    """CLOSED phase 주방 존 1틱 판정. (새 상태, 발행 명령 | None)."""
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")

    freshness = classify_freshness(observations, now, zone_config)
    pair = fresh_pair(observations, now, zone_config)

    def both_at_least(threshold: float) -> bool:
        return pair is not None and all(o.temperature >= threshold for o in pair)

    def both_at_most(threshold: float) -> bool:
        return pair is not None and all(o.temperature <= threshold for o in pair)

    if state.phase is KitchenFsmPhase.VENTING:
        # 재과열은 코일 건조보다 우선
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
            if state.stale_halted:
                return state, None
            # fresh→stale 전환: 공격 냉방(22/HIGH) 방치 방지 — H로 1회 해제 후 정지
            return state.model_copy(update={"stale_halted": True}), _release_command(config)
        if state.stale_halted:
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
