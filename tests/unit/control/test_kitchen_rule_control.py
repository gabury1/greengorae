"""kitchen_rule_service + pre_open 판정 단위 테스트.

스펙 §3(PRE_OPEN)·§5(주방 FSM)·§6(주방 stale).
주방 FSM: IDLE --(fresh2 T≥28)--> COOLING --(fresh2 T≤25)--> VENTING --(30분)--> IDLE
VENTING 중 fresh2 T≥28 → COOLING 복귀 (식재료 보호 > 코일 건조).
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.core.domain.models.control.enums.kitchen_fsm_phase import KitchenFsmPhase
from app.core.domain.models.control.values.desired_command import DesiredCommand
from app.core.domain.models.control.values.kitchen_control_state import KitchenControlState
from app.core.domain.models.control.values.zone_control_state import ZoneControlState
from app.core.domain.models.control.values.zone_observation import ZoneObservation
from app.core.domain.services.control.kitchen_rule_service import (
    KitchenRuleConfig,
    step_kitchen_closed,
)
from app.core.domain.services.control.zone_rule_service import ZoneRuleConfig, command_for_mode
from app.core.domain.services.control.pre_open_service import step_zone_pre_open

_KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 7, 10, 22, 0, tzinfo=_KST)

ZCFG = ZoneRuleConfig(low_c=22.0, mid_c=23.0, high_c=24.0)
KCFG = KitchenRuleConfig(
    trigger_c=28.0,
    stop_c=25.0,
    target_c=22.0,
    vent_seconds=1800,
    high_c=24.0,
)

OFF = DesiredCommand(power=False)
KITCHEN_COOL = DesiredCommand(power=True, mode="COOL", temp=22, fan="HIGH")
KITCHEN_VENT = DesiredCommand(power=True, mode="FAN", fan="AUTO")


def _obs(
    minutes_ago: float,
    temp: float | None,
    rh: float | None = 50.0,
) -> ZoneObservation:
    return ZoneObservation(
        temperature=temp,
        humidity=rh,
        measured_at=NOW - timedelta(minutes=minutes_ago),
    )


def _pair(t1: float, t2: float):
    return [_obs(2, t1), _obs(4, t2)]


class TestKitchenIdle:
    def test_hot_pair_starts_cooling(self):
        state = KitchenControlState(phase=KitchenFsmPhase.IDLE)
        new, cmd = step_kitchen_closed(state, _pair(28.4, 28.1), NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.COOLING
        assert cmd == KITCHEN_COOL

    def test_single_hot_observation_does_not_start(self):
        state = KitchenControlState(phase=KitchenFsmPhase.IDLE)
        new, cmd = step_kitchen_closed(state, [_obs(2, 29.0)], NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.IDLE
        assert cmd is None

    def test_stale_never_starts_cooling(self):
        state = KitchenControlState(phase=KitchenFsmPhase.IDLE)
        new, cmd = step_kitchen_closed(state, [_obs(20, 30.0)], NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.IDLE
        assert cmd is None

    def test_warm_but_below_trigger_stays_idle(self):
        state = KitchenControlState(phase=KitchenFsmPhase.IDLE)
        new, cmd = step_kitchen_closed(state, _pair(27.5, 27.9), NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.IDLE
        assert cmd is None


class TestKitchenCooling:
    def test_cooled_pair_enters_venting_with_timer(self):
        state = KitchenControlState(phase=KitchenFsmPhase.COOLING)
        new, cmd = step_kitchen_closed(state, _pair(24.8, 25.0), NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.VENTING
        assert cmd == KITCHEN_VENT
        assert new.venting_until == NOW + timedelta(seconds=1800)

    def test_between_stop_and_trigger_keeps_cooling(self):
        state = KitchenControlState(phase=KitchenFsmPhase.COOLING)
        new, cmd = step_kitchen_closed(state, _pair(26.5, 26.8), NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.COOLING
        assert cmd is None  # desired 불변 — 재발행은 재단언 타이머 몫

    def test_going_stale_releases_to_high_and_halts(self):
        state = KitchenControlState(phase=KitchenFsmPhase.COOLING)
        new, cmd = step_kitchen_closed(state, [_obs(20, 27.0)], NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.COOLING
        assert new.stale_halted is True
        assert cmd == DesiredCommand(power=True, mode="COOL", temp=24, fan="AUTO")

    def test_halted_cooling_recovers_with_fresh_pair(self):
        state = KitchenControlState(phase=KitchenFsmPhase.COOLING, stale_halted=True)
        new, cmd = step_kitchen_closed(state, _pair(26.0, 26.2), NOW, KCFG, ZCFG)
        assert new.stale_halted is False
        assert new.phase is KitchenFsmPhase.COOLING
        assert cmd == KITCHEN_COOL  # 냉각 재개

    def test_halted_cooling_recovers_and_finishes_if_cooled(self):
        state = KitchenControlState(phase=KitchenFsmPhase.COOLING, stale_halted=True)
        new, cmd = step_kitchen_closed(state, _pair(24.5, 24.9), NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.VENTING
        assert cmd == KITCHEN_VENT


class TestKitchenVenting:
    def test_timer_expiry_turns_off(self):
        state = KitchenControlState(
            phase=KitchenFsmPhase.VENTING,
            venting_until=NOW - timedelta(seconds=1),
        )
        new, cmd = step_kitchen_closed(state, _pair(26.0, 26.0), NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.IDLE
        assert new.venting_until is None
        assert cmd == OFF

    def test_timer_running_no_command(self):
        state = KitchenControlState(
            phase=KitchenFsmPhase.VENTING,
            venting_until=NOW + timedelta(seconds=900),
        )
        new, cmd = step_kitchen_closed(state, _pair(26.0, 26.0), NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.VENTING
        assert cmd is None

    def test_reheat_returns_to_cooling(self):
        state = KitchenControlState(
            phase=KitchenFsmPhase.VENTING,
            venting_until=NOW + timedelta(seconds=900),
        )
        new, cmd = step_kitchen_closed(state, _pair(28.2, 28.6), NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.COOLING
        assert new.venting_until is None
        assert cmd == KITCHEN_COOL

    def test_stale_keeps_timer_and_completes(self):
        """VENTING은 stale이어도 저장된 타이머까지 수행 후 OFF (스펙 §6)."""
        state = KitchenControlState(
            phase=KitchenFsmPhase.VENTING,
            venting_until=NOW - timedelta(seconds=10),
        )
        new, cmd = step_kitchen_closed(state, [], NOW, KCFG, ZCFG)
        assert new.phase is KitchenFsmPhase.IDLE
        assert cmd == OFF


class TestPreOpen:
    def test_default_is_low_high_blast(self):
        state = ZoneControlState()
        new = step_zone_pre_open(state, [], NOW, ZCFG)  # stale이어도 예약 기동
        assert new.desired == DesiredCommand(power=True, mode="COOL", temp=22, fan="HIGH")
        assert new.fsm.value == "BOOST"

    def test_relaxes_to_mid_when_already_cool(self):
        state = ZoneControlState()
        obs = [_obs(2, 22.8), _obs(4, 22.5)]
        new = step_zone_pre_open(state, obs, NOW, ZCFG)
        assert new.desired == command_for_mode_mid()
        assert new.pre_open_relaxed is True
        assert new.fsm.value == "HOLD"

    def test_no_return_to_low_after_relaxation(self):
        state = ZoneControlState(pre_open_relaxed=True)
        obs = [_obs(2, 23.9), _obs(4, 24.2)]  # 다시 더워져도
        new = step_zone_pre_open(state, obs, NOW, ZCFG)
        assert new.desired == command_for_mode_mid()

    def test_partial_freshness_keeps_blast(self):
        state = ZoneControlState()
        new = step_zone_pre_open(state, [_obs(2, 22.0)], NOW, ZCFG)
        assert new.desired.temp == 22
        assert new.pre_open_relaxed is False


def command_for_mode_mid() -> DesiredCommand:
    return DesiredCommand(power=True, mode="COOL", temp=23, fan="AUTO")
