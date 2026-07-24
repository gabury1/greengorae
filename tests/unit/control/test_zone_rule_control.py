"""zone_rule_service 단위 테스트 — fresh 2회 판정 + HOLD/BOOST/ECO FSM.

스펙 §4(존 FSM)·§6(센서 신뢰 규칙).
- 모든 전이는 fresh 2회(최근 관측 2개, 600초 이내, 간격 60~600초) 필요.
- RH soft gate: soft ECO 진입은 fresh 2회 모두 RH<65%일 때만. T<L이면 RH 무관(과냉 우선).
- stale fail-safe: BOOST 중 stale → COOL(H) 1회 후 정지. HOLD/ECO 중 stale → 무발행 정지.
"""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app.core.domain.models.control.enums.zone_fsm_mode import ZoneFsmMode
from app.core.domain.models.control.values.desired_command import DesiredCommand
from app.core.domain.models.control.values.zone_control_state import ZoneControlState
from app.core.domain.models.control.values.zone_observation import ZoneObservation
from app.core.domain.services.control.zone_rule_service import (
    Freshness,
    ZoneRuleConfig,
    classify_freshness,
    command_for_mode,
    step_zone_open,
)

_KST = ZoneInfo("Asia/Seoul")
NOW = datetime(2026, 7, 10, 14, 0, tzinfo=_KST)

CFG = ZoneRuleConfig(low_c=22.0, mid_c=23.0, high_c=24.0, deadband_c=0.5)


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


def _pair(t1: float, t2: float, rh1: float | None = 50.0, rh2: float | None = 50.0):
    """fresh 2회 조건을 만족하는 관측쌍 (2분 전, 4분 전)."""
    return [_obs(2, t1, rh1), _obs(4, t2, rh2)]


# ── 명령 매핑 ────────────────────────────────────────────────────────────────


class TestCommandForMode:
    def test_hold_is_cool_mid_auto(self):
        assert command_for_mode(ZoneFsmMode.HOLD, CFG) == DesiredCommand(
            power=True,
            mode="COOL",
            temp=23,
            fan="AUTO",
        )

    def test_boost_is_cool_low_auto(self):
        assert command_for_mode(ZoneFsmMode.BOOST, CFG) == DesiredCommand(
            power=True,
            mode="COOL",
            temp=22,
            fan="AUTO",
        )

    def test_eco_is_cool_high_auto(self):
        assert command_for_mode(ZoneFsmMode.ECO, CFG) == DesiredCommand(
            power=True,
            mode="COOL",
            temp=24,
            fan="AUTO",
        )


# ── fresh 2회 판정 ───────────────────────────────────────────────────────────


class TestFreshness:
    def test_no_observations_is_stale(self):
        assert classify_freshness([], NOW, CFG) is Freshness.STALE

    def test_latest_older_than_600s_is_stale(self):
        assert classify_freshness([_obs(11, 23.0)], NOW, CFG) is Freshness.STALE

    def test_single_fresh_observation_is_partial(self):
        assert classify_freshness([_obs(2, 23.0)], NOW, CFG) is Freshness.PARTIAL

    def test_valid_pair_is_fresh(self):
        assert classify_freshness(_pair(23.0, 23.0), NOW, CFG) is Freshness.FRESH_PAIR

    def test_pair_gap_under_60s_is_partial(self):
        obs = [_obs(2, 23.0), _obs(2.5, 23.0)]  # 간격 30초
        assert classify_freshness(obs, NOW, CFG) is Freshness.PARTIAL

    def test_pair_with_old_second_observation_is_partial(self):
        obs = [_obs(2, 23.0), _obs(11, 23.0)]  # 두 번째가 stale
        assert classify_freshness(obs, NOW, CFG) is Freshness.PARTIAL

    def test_temperature_none_not_counted(self):
        obs = [_obs(2, None), _obs(4, 23.0)]
        assert classify_freshness(obs, NOW, CFG) is Freshness.PARTIAL

    def test_unordered_input_is_sorted_internally(self):
        obs = [_obs(4, 23.0), _obs(2, 23.0)]  # 오래된 것 먼저
        assert classify_freshness(obs, NOW, CFG) is Freshness.FRESH_PAIR


# ── HOLD 전이 ────────────────────────────────────────────────────────────────


class TestHoldTransitions:
    def _state(self) -> ZoneControlState:
        # 확립된 HOLD 상태 (desired 있음 — 콜드스타트 아님)
        return ZoneControlState(fsm=ZoneFsmMode.HOLD, desired=command_for_mode(ZoneFsmMode.HOLD, CFG))

    def test_hot_pair_enters_boost(self):
        new = step_zone_open(self._state(), _pair(23.5, 23.6), NOW, CFG)
        assert new.fsm is ZoneFsmMode.BOOST
        assert new.desired == command_for_mode(ZoneFsmMode.BOOST, CFG)

    def test_one_hot_one_mild_stays_hold(self):
        new = step_zone_open(self._state(), _pair(23.6, 23.2), NOW, CFG)
        assert new.fsm is ZoneFsmMode.HOLD

    def test_cool_dry_pair_enters_eco(self):
        new = step_zone_open(self._state(), _pair(22.4, 22.5, rh1=55, rh2=58), NOW, CFG)
        assert new.fsm is ZoneFsmMode.ECO
        assert new.desired == command_for_mode(ZoneFsmMode.ECO, CFG)

    def test_cool_humid_pair_blocked_by_rh_gate(self):
        new = step_zone_open(self._state(), _pair(22.4, 22.5, rh1=70, rh2=68), NOW, CFG)
        assert new.fsm is ZoneFsmMode.HOLD  # 제습 지속 우선

    def test_rh_unknown_blocks_soft_eco(self):
        new = step_zone_open(
            self._state(),
            _pair(22.4, 22.5, rh1=None, rh2=None),
            NOW,
            CFG,
        )
        assert new.fsm is ZoneFsmMode.HOLD

    def test_overcool_below_low_enters_eco_regardless_of_rh(self):
        new = step_zone_open(self._state(), _pair(21.5, 21.8, rh1=80, rh2=80), NOW, CFG)
        assert new.fsm is ZoneFsmMode.ECO  # 과냉 방지 > 습도

    def test_band_interior_stays_hold(self):
        new = step_zone_open(self._state(), _pair(23.0, 23.1), NOW, CFG)
        assert new.fsm is ZoneFsmMode.HOLD
        assert new.desired == command_for_mode(ZoneFsmMode.HOLD, CFG)

    def test_partial_freshness_holds_transition(self):
        new = step_zone_open(self._state(), [_obs(2, 23.9)], NOW, CFG)
        assert new.fsm is ZoneFsmMode.HOLD  # 관측 1개 → 전이 보류


# ── BOOST 전이 ───────────────────────────────────────────────────────────────


class TestBoostTransitions:
    def _state(self) -> ZoneControlState:
        return ZoneControlState(fsm=ZoneFsmMode.BOOST, desired=command_for_mode(ZoneFsmMode.BOOST, CFG))

    def test_returns_to_hold_at_or_below_mid(self):
        new = step_zone_open(self._state(), _pair(23.0, 22.9), NOW, CFG)
        assert new.fsm is ZoneFsmMode.HOLD

    def test_stays_boost_above_mid(self):
        new = step_zone_open(self._state(), _pair(23.2, 23.4), NOW, CFG)
        assert new.fsm is ZoneFsmMode.BOOST

    def test_overcool_jumps_directly_to_eco(self):
        new = step_zone_open(self._state(), _pair(21.5, 21.9), NOW, CFG)
        assert new.fsm is ZoneFsmMode.ECO  # 과냉 직행 허용 (유일한 2단계 점프)


# ── ECO 전이 ─────────────────────────────────────────────────────────────────


class TestEcoTransitions:
    def _state(self) -> ZoneControlState:
        return ZoneControlState(fsm=ZoneFsmMode.ECO, desired=command_for_mode(ZoneFsmMode.ECO, CFG))

    def test_returns_to_hold_at_or_above_mid(self):
        new = step_zone_open(self._state(), _pair(23.0, 23.2), NOW, CFG)
        assert new.fsm is ZoneFsmMode.HOLD

    def test_humid_pair_above_low_returns_to_hold(self):
        new = step_zone_open(self._state(), _pair(22.3, 22.4, rh1=70, rh2=72), NOW, CFG)
        assert new.fsm is ZoneFsmMode.HOLD  # 습도 복귀 규칙

    def test_below_low_stays_eco_even_humid(self):
        new = step_zone_open(self._state(), _pair(21.5, 21.7, rh1=80, rh2=80), NOW, CFG)
        assert new.fsm is ZoneFsmMode.ECO

    def test_dry_between_low_and_mid_stays_eco(self):
        new = step_zone_open(self._state(), _pair(22.4, 22.6, rh1=50, rh2=50), NOW, CFG)
        assert new.fsm is ZoneFsmMode.ECO


# ── stale fail-safe ──────────────────────────────────────────────────────────


class TestStaleFailSafe:
    def test_boost_going_stale_releases_to_high_once_and_halts(self):
        state = ZoneControlState(
            fsm=ZoneFsmMode.BOOST,
            desired=command_for_mode(ZoneFsmMode.BOOST, CFG),
        )
        new = step_zone_open(state, [_obs(15, 23.0)], NOW, CFG)
        assert new.stale_halted is True
        # "아는 마지막 공격 명령만 보수적으로 해제" — H로 1회
        assert new.desired == command_for_mode(ZoneFsmMode.ECO, CFG)

    def test_hold_going_stale_halts_without_command_change(self):
        state = ZoneControlState(
            fsm=ZoneFsmMode.HOLD,
            desired=command_for_mode(ZoneFsmMode.HOLD, CFG),
        )
        new = step_zone_open(state, [], NOW, CFG)
        assert new.stale_halted is True
        assert new.desired == state.desired  # 변경 없음 → 발행 없음

    def test_eco_going_stale_halts_without_command_change(self):
        state = ZoneControlState(
            fsm=ZoneFsmMode.ECO,
            desired=command_for_mode(ZoneFsmMode.ECO, CFG),
        )
        new = step_zone_open(state, [_obs(20, 24.0)], NOW, CFG)
        assert new.stale_halted is True
        assert new.desired == state.desired

    def test_halted_zone_recovers_to_hold_on_fresh_pair(self):
        state = ZoneControlState(
            fsm=ZoneFsmMode.BOOST,
            desired=command_for_mode(ZoneFsmMode.ECO, CFG),
            stale_halted=True,
        )
        new = step_zone_open(state, _pair(23.0, 23.0), NOW, CFG)
        assert new.stale_halted is False
        assert new.fsm is ZoneFsmMode.HOLD
        assert new.desired == command_for_mode(ZoneFsmMode.HOLD, CFG)

    def test_halted_zone_stays_halted_without_fresh_pair(self):
        state = ZoneControlState(
            fsm=ZoneFsmMode.BOOST,
            desired=command_for_mode(ZoneFsmMode.ECO, CFG),
            stale_halted=True,
        )
        new = step_zone_open(state, [_obs(2, 23.0)], NOW, CFG)  # PARTIAL
        assert new.stale_halted is True
        assert new.desired == state.desired


class TestColdStart:
    """스펙 §4: 콜드스타트(desired 없음)는 관측과 무관하게 COOL(M)/AUTO 1회 → HOLD.

    codex 검증 P0-4: 재시작 직후 hot pair가 곧바로 BOOST(L)를 쏘던 스펙 위반 수정.
    """

    def test_cold_start_hot_pair_still_holds_first(self):
        state = ZoneControlState()  # desired=None
        new = step_zone_open(state, _pair(23.8, 23.9), NOW, CFG)
        assert new.fsm is ZoneFsmMode.HOLD
        assert new.desired == command_for_mode(ZoneFsmMode.HOLD, CFG)

    def test_cold_start_stale_sends_hold_once_and_halts(self):
        state = ZoneControlState()
        new = step_zone_open(state, [], NOW, CFG)
        assert new.desired == command_for_mode(ZoneFsmMode.HOLD, CFG)
        assert new.stale_halted is True

    def test_second_tick_after_cold_start_can_transition(self):
        state = ZoneControlState(fsm=ZoneFsmMode.HOLD, desired=command_for_mode(ZoneFsmMode.HOLD, CFG))
        new = step_zone_open(state, _pair(23.8, 23.9), NOW, CFG)
        assert new.fsm is ZoneFsmMode.BOOST


class TestFutureObservations:
    """codex 검증 P0-5: clock skew·미래 timestamp 관측은 판정에 쓰지 않는다."""

    def test_future_observations_are_ignored(self):
        from datetime import timedelta

        future = [
            ZoneObservation(
                temperature=23.0,
                humidity=50.0,
                measured_at=NOW + timedelta(minutes=1),
            ),
            ZoneObservation(
                temperature=23.0,
                humidity=50.0,
                measured_at=NOW + timedelta(minutes=3),
            ),
        ]
        assert classify_freshness(future, NOW, CFG) is Freshness.STALE

    def test_slight_clock_skew_tolerated(self):
        from datetime import timedelta

        obs = [
            ZoneObservation(
                temperature=23.0,
                humidity=50.0,
                measured_at=NOW + timedelta(seconds=10),
            ),  # 30초 허용 내
            ZoneObservation(
                temperature=23.0,
                humidity=50.0,
                measured_at=NOW - timedelta(minutes=2),
            ),
        ]
        assert classify_freshness(obs, NOW, CFG) is Freshness.FRESH_PAIR


class TestHighFrequencySensor:
    """Fable 적대검증 생존 개선안 controls-1: 30초 보고 주기 센서에서 FSM 동결 방지.

    파일럿 펌웨어는 30초마다 보고한다(config: 리포트 주기 30s×3=offline 90s).
    '최신 2개' 고정 선택이면 간격 30초 < 60초라 영원히 PARTIAL → 전이 불능.
    수정: 최신 유효 관측 + 그보다 60~600초 이전인 가장 최근 관측을 쌍으로 탐색.
    """

    def _cadence_obs(self, period_seconds: float, count: int, temp: float):
        from datetime import timedelta

        return [
            ZoneObservation(
                temperature=temp,
                humidity=50.0,
                measured_at=NOW - timedelta(seconds=period_seconds * i),
            )
            for i in range(1, count + 1)
        ]

    def test_30s_cadence_forms_fresh_pair(self):
        obs = self._cadence_obs(30, 8, 23.0)  # 30초 간격 8개
        assert classify_freshness(obs, NOW, CFG) is Freshness.FRESH_PAIR

    def test_30s_cadence_pair_spans_at_least_60s(self):
        from app.core.domain.services.control.zone_rule_service import fresh_pair

        obs = self._cadence_obs(30, 8, 23.0)
        pair = fresh_pair(obs, NOW, CFG)
        assert pair is not None
        gap = (pair[0].measured_at - pair[1].measured_at).total_seconds()
        assert 60 <= gap <= 600

    def test_30s_cadence_fsm_transitions(self):
        obs = self._cadence_obs(30, 8, 23.8)  # 전부 hot
        state = ZoneControlState(fsm=ZoneFsmMode.HOLD, desired=command_for_mode(ZoneFsmMode.HOLD, CFG))
        new = step_zone_open(state, obs, NOW, CFG)
        assert new.fsm is ZoneFsmMode.BOOST

    def test_only_two_close_observations_still_partial(self):
        obs = self._cadence_obs(30, 2, 23.0)  # 30초·60초 전 — 60초 쌍 존재
        # 최신(30초 전) + 60초 이전 조건: 두 번째는 60초 전 → 간격 30초 < 60 → 쌍 불가?
        # 아니다: 최신과 두 번째의 간격은 30초. 유효쌍 없음 → PARTIAL.
        assert classify_freshness(obs, NOW, CFG) is Freshness.PARTIAL
