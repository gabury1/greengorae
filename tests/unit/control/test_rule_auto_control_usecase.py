"""RuleAutoControlUsecase 단위 테스트 — 규칙 기반 자동제어 orchestration.

스펙 §2(우선순위)·§3(phase)·§7(재단언)·§8(오버라이드)·§10(설정).
FSM 자체는 zone/kitchen 단위테스트가 커버 — 여기서는 경계만 검증한다:
설정 없으면 미시작, off 게이트, phase 라우팅, dedup, 재단언, shadow, 부분실패.
"""
import pytest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.core.application.control.rule_auto_control_usecase import (
    RuleAutoControlUsecase,
)
from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.models.control import ControlPolicy
from app.core.domain.models.device import Hub, Node
from app.core.domain.models.rule_control import (
    DesiredCommand,
    StorePhase,
    StoreRuleControlState,
    ZoneObservation,
)
from app.core.domain.models.schedule import (
    ControlOverride,
    OperatingHourGroup,
    OperatingSchedule,
    StoreSchedule,
)
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.hub_service import HubService
from tests.unit.control.test_control_mapping import _aircon, _sensor_node

pytestmark = pytest.mark.asyncio

_KST = ZoneInfo("Asia/Seoul")
_HUB_ID = uuid4()
_HUB_MAC = "HUB:MAC:01"

# 10:00~21:00 매일 영업
OPEN_NOW = datetime(2026, 7, 10, 12, 0, tzinfo=_KST)
PRE_OPEN_NOW = datetime(2026, 7, 10, 9, 55, tzinfo=_KST)
PRE_CLOSE_NOW = datetime(2026, 7, 10, 20, 45, tzinfo=_KST)
CLOSED_NOW = datetime(2026, 7, 10, 22, 0, tzinfo=_KST)

# IR payload 정수 계약 (protocol.h)
MODE_COOL, MODE_FAN = 1, 4
FAN_AUTO, FAN_HIGH = 0, 3


def _ir_node(mac: str) -> Node:
    now = datetime.now(timezone.utc)
    return Node(id=uuid4(), hub_id=_HUB_ID, mac_address=mac, node_type="IR_NODE",
                firmware_version="1.0", status="ONLINE", created_at=now, updated_at=now)


def _awn(name: str, ir_mac: str, sensor_mac: str) -> AirconWithNodes:
    return AirconWithNodes(
        aircon=_aircon(name),
        sensor_node=_sensor_node(sensor_mac),
        ir_node=_ir_node(ir_mac),
    )


def _hub() -> Hub:
    now = datetime.now(timezone.utc)
    return Hub(id=_HUB_ID, name="hub", mac_address=_HUB_MAC, created_at=now, updated_at=now)


def _policy(parameters: dict | None = None) -> ControlPolicy:
    now = datetime.now(timezone.utc)
    return ControlPolicy(
        id=uuid4(), store_id=uuid4(), name="default",
        min_target_temp=Decimal("22.0"), max_target_temp=Decimal("24.0"),
        default_target_temp=Decimal("23.0"), temperature_deadband_c=Decimal("0.5"),
        min_command_interval_seconds=300, parameters=parameters,
        created_at=now, updated_at=now,
    )


def _schedule() -> StoreSchedule:
    return StoreSchedule(
        operating=OperatingSchedule(
            hours=[OperatingHourGroup(days=[1, 2, 3, 4, 5, 6, 7], open="10:00", close="21:00")]
        )
    )


def _obs_pair(now: datetime, t1: float, t2: float, rh: float = 50.0) -> list[ZoneObservation]:
    return [
        ZoneObservation(temperature=t1, humidity=rh, measured_at=now - timedelta(minutes=2)),
        ZoneObservation(temperature=t2, humidity=rh, measured_at=now - timedelta(minutes=4)),
    ]


class _FakeDeviceRepo:
    def __init__(self, awns, hubs):
        self._awns, self._hubs = awns, hubs

    def find_aircons_with_nodes(self, store_id):
        return self._awns

    def find_hubs_by_store(self, store_id):
        return self._hubs


class _FakeCommandService:
    def __init__(self, fail_targets: set[str] | None = None):
        self.sent: list[tuple[str, object]] = []  # (hub_mac, Command)
        self._fail_targets = fail_targets or set()

    async def send_command(self, hub_mac, commands):
        for c in commands:
            if c.target in self._fail_targets:
                raise RuntimeError(f"send failed: {c.target}")
            self.sent.append((hub_mac, c))


class _FakeStoreRepo:
    def __init__(self, schedule, fail_record=False):
        self._schedule = schedule
        self._fail_record = fail_record
        self.recorded_device_commands = []   # (cmd_id, aircon_id, node_id, hub_id, payload)
        self.saved_last_occupied = []

    def get_store_schedule(self, store_id):
        return self._schedule

    def record_rule_device_command(self, cmd_id, aircon_id, node_id, hub_id, payload):
        if self._fail_record:
            raise RuntimeError("device_commands insert failed")
        self.recorded_device_commands.append((cmd_id, aircon_id, node_id, hub_id, payload))

    def save_last_occupied(self, store_id, occupied):
        self.saved_last_occupied.append(occupied)


class _FakeOverrideRepo:
    def __init__(self, active=None):
        self._active = active or []

    def transition_due_overrides(self, store_id, now):
        return list(self._active), []


class _FakeStateRepo:
    def __init__(self):
        self._by_store: dict[str, StoreRuleControlState] = {}
        self.save_count = 0

    def load(self, store_id):
        return self._by_store.get(store_id)

    def save(self, store_id, state):
        self._by_store[store_id] = state
        self.save_count += 1


class _FakeReadingRepo:
    def __init__(self, by_node=None):
        self.by_node = by_node or {}

    def get_recent_observations(self, node_ids, per_node=2):
        return {n: obs for n, obs in self.by_node.items() if n in node_ids}


class _FakePolicyRepo:
    def __init__(self, policy):
        self._policy = policy

    def get_active_store_policy(self, store_id):
        return self._policy


def _override(kind: str, payload=None) -> ControlOverride:
    return ControlOverride(
        id=str(uuid4()), store_id="s1", kind=kind, payload=payload,
        effective_from=datetime(2026, 7, 1, tzinfo=timezone.utc),
        effective_until=None if kind != "setpoint"
        else datetime(2027, 1, 1, tzinfo=timezone.utc),
        status="active",
    )


def _build(
    awns,
    *,
    policy=_policy,
    schedule=None,
    readings=None,
    overrides=None,
    shadow=False,
    fail_targets=None,
    state_repo=None,
):
    device_repo = _FakeDeviceRepo(awns, [_hub()])
    cmd = _FakeCommandService(fail_targets=fail_targets)
    state = state_repo or _FakeStateRepo()
    store_repo = _FakeStoreRepo(schedule if schedule is not None else _schedule())
    usecase = RuleAutoControlUsecase(
        aircon_service=AirconService(device_repo),
        hub_service=HubService(device_repo),
        command_service=cmd,
        store_repo=store_repo,
        override_repo=_FakeOverrideRepo(overrides),
        state_repo=state,
        reading_repo=_FakeReadingRepo(readings),
        policy_repo=_FakePolicyRepo(policy() if callable(policy) else policy),
        shadow=shadow,
    )
    return usecase, cmd, state


class TestNotConfigured:
    async def test_no_policy_skips_all_commands(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        usecase, cmd, _ = _build(awns, policy=lambda: None)
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "NOT_CONFIGURED"
        assert cmd.sent == []

    async def test_invalid_policy_range_skips(self):
        bad = _policy()
        bad = bad.model_copy(update={"min_target_temp": Decimal("25.0")})  # L>M
        awns = [_awn("홀", "IR:01", "SN:01")]
        usecase, cmd, _ = _build(awns, policy=lambda: bad)
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "NOT_CONFIGURED"
        assert cmd.sent == []

    async def test_no_operating_hours_skips(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        usecase, cmd, _ = _build(awns, schedule=StoreSchedule())
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "NOT_CONFIGURED"
        assert cmd.sent == []


class TestOffGate:
    async def test_off_override_sends_off_once_then_dedups(self):
        awns = [_awn("홀", "IR:01", "SN:01"), _awn("주방", "IR:02", "SN:02")]
        usecase, cmd, state = _build(awns, overrides=[_override("off")])

        r1 = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert r1.status == "OFF_GATE"
        assert len(cmd.sent) == 2
        assert all(c.payload == {"power": False} for _, c in cmd.sent)

        r2 = await usecase.run_cycle("s1", now=OPEN_NOW + timedelta(minutes=5))
        assert len(cmd.sent) == 2  # 재발행 없음 (OFF 재단언 금지)


class TestOpenPhase:
    async def test_cold_start_sends_hold_mid(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        usecase, cmd, state = _build(
            awns, readings={node_id: _obs_pair(OPEN_NOW, 23.0, 23.1)}
        )
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "OK"
        assert result.phase is StorePhase.OPEN
        assert len(cmd.sent) == 1
        payload = cmd.sent[0][1].payload
        assert payload == {"power": True, "mode": MODE_COOL, "temp": 23, "fan": FAN_AUTO}

    async def test_hot_pair_boosts_and_dedups_next_tick(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        readings = {node_id: _obs_pair(OPEN_NOW, 23.8, 23.6)}
        usecase, cmd, state = _build(awns, readings=readings)

        await usecase.run_cycle("s1", now=OPEN_NOW)  # 콜드스타트 HOLD(M)
        next_now = OPEN_NOW + timedelta(minutes=10)
        readings[node_id] = _obs_pair(next_now, 23.8, 23.6)
        await usecase.run_cycle("s1", now=next_now)  # HOLD→BOOST
        assert cmd.sent[-1][1].payload["temp"] == 22

        third_now = next_now + timedelta(minutes=5)
        readings[node_id] = _obs_pair(third_now, 23.7, 23.8)
        sent_before = len(cmd.sent)
        await usecase.run_cycle("s1", now=third_now)  # BOOST 유지 — 발행 없음
        assert len(cmd.sent) == sent_before

    async def test_min_command_interval_suppresses_fsm_flip(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        readings = {node_id: _obs_pair(OPEN_NOW, 23.0, 23.0)}
        usecase, cmd, state = _build(awns, readings=readings)
        await usecase.run_cycle("s1", now=OPEN_NOW)  # HOLD 발행 (acked=now)

        soon = OPEN_NOW + timedelta(seconds=100)  # < 300s
        readings[node_id] = _obs_pair(soon, 23.8, 23.9)
        await usecase.run_cycle("s1", now=soon)
        assert len(cmd.sent) == 1  # 전환 억제
        # 상태도 HOLD 유지 (억제는 명령만이 아니라 전이 자체)
        saved = state.load("s1")
        assert saved.zones[str(awns[0].aircon.id)].fsm.value == "HOLD"

    async def test_reassert_after_30_minutes(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        readings = {node_id: _obs_pair(OPEN_NOW, 23.0, 23.1)}
        usecase, cmd, state = _build(awns, readings=readings)
        await usecase.run_cycle("s1", now=OPEN_NOW)
        assert len(cmd.sent) == 1

        later = OPEN_NOW + timedelta(minutes=31)
        readings[node_id] = _obs_pair(later, 23.0, 23.1)
        await usecase.run_cycle("s1", now=later)
        assert len(cmd.sent) == 2  # 동일 명령이지만 재단언
        assert cmd.sent[-1][1].payload["temp"] == 23


class TestPreOpenPhase:
    async def test_blast_low_high(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        usecase, cmd, _ = _build(awns)  # 관측 없음(stale)이어도 예약 기동
        result = await usecase.run_cycle("s1", now=PRE_OPEN_NOW)
        assert result.phase is StorePhase.PRE_OPEN
        assert cmd.sent[0][1].payload == {
            "power": True, "mode": MODE_COOL, "temp": 22, "fan": FAN_HIGH,
        }


class TestPreClosePhase:
    async def test_fan_by_default(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        usecase, cmd, _ = _build(awns)
        result = await usecase.run_cycle("s1", now=PRE_CLOSE_NOW)
        assert result.phase is StorePhase.PRE_CLOSE
        payload = cmd.sent[0][1].payload
        assert payload["mode"] == MODE_FAN
        assert payload["power"] is True
        assert "temp" not in payload

    async def test_disabled_keeps_open_fsm(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        policy = _policy(parameters={"rule_control": {"pre_close_fan_enabled": False}})
        usecase, cmd, _ = _build(
            awns, policy=lambda: policy,
            readings={node_id: _obs_pair(PRE_CLOSE_NOW, 23.0, 23.0)},
        )
        await usecase.run_cycle("s1", now=PRE_CLOSE_NOW)
        assert cmd.sent[0][1].payload["mode"] == MODE_COOL  # OPEN FSM 유지


class TestClosedPhase:
    async def test_closed_entry_turns_general_zones_off(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        usecase, cmd, state = _build(awns)
        result = await usecase.run_cycle("s1", now=CLOSED_NOW)
        assert result.phase is StorePhase.CLOSED
        assert cmd.sent[0][1].payload == {"power": False}

        # 다음 틱 — OFF 재발행 없음
        await usecase.run_cycle("s1", now=CLOSED_NOW + timedelta(minutes=5))
        assert len(cmd.sent) == 1

    async def test_hot_kitchen_starts_cooling(self):
        hall = _awn("홀", "IR:01", "SN:01")
        kitchen = _awn("주방", "IR:02", "SN:02")
        kitchen_node_id = str(kitchen.sensor_node.id)
        policy = _policy(
            parameters={"rule_control": {"kitchen_sensor_node_id": kitchen_node_id}}
        )
        readings = {kitchen_node_id: _obs_pair(CLOSED_NOW, 28.5, 28.2)}
        usecase, cmd, _ = _build([hall, kitchen], policy=lambda: policy, readings=readings)

        # CLOSED 진입 틱: 전 존 기준 OFF (주방 포함 — P0-2)
        await usecase.run_cycle("s1", now=CLOSED_NOW)
        by_target = {c.target: c.payload for _, c in cmd.sent}
        assert by_target["IR:01"] == {"power": False}
        assert by_target["IR:02"] == {"power": False}

        # 다음 틱부터 주방 FSM: IDLE → COOLING
        next_now = CLOSED_NOW + timedelta(minutes=5)
        readings[kitchen_node_id] = _obs_pair(next_now, 28.5, 28.2)
        await usecase.run_cycle("s1", now=next_now)
        assert cmd.sent[-1][1].payload == {
            "power": True, "mode": MODE_COOL, "temp": 22, "fan": FAN_HIGH,
        }

    async def test_no_kitchen_config_means_off_only(self):
        kitchen = _awn("주방", "IR:02", "SN:02")
        kitchen_node_id = str(kitchen.sensor_node.id)
        usecase, cmd, _ = _build(
            [kitchen],
            readings={kitchen_node_id: _obs_pair(CLOSED_NOW, 29.0, 29.0)},
        )
        await usecase.run_cycle("s1", now=CLOSED_NOW)
        assert [c.payload for _, c in cmd.sent] == [{"power": False}]


class TestOverrides:
    async def test_setpoint_override_fixes_temperature(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        usecase, cmd, _ = _build(
            awns,
            overrides=[_override("setpoint", payload={"target_temp_c": 20.0})],
            readings={node_id: _obs_pair(OPEN_NOW, 21.0, 21.0)},  # FSM이면 ECO였을 상황
        )
        await usecase.run_cycle("s1", now=OPEN_NOW)
        assert cmd.sent[0][1].payload == {
            "power": True, "mode": MODE_COOL, "temp": 20, "fan": FAN_AUTO,
        }

    async def test_on_override_makes_closed_effective_open(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        usecase, cmd, _ = _build(
            awns,
            overrides=[_override("on")],
            readings={node_id: _obs_pair(CLOSED_NOW, 23.0, 23.0)},
        )
        result = await usecase.run_cycle("s1", now=CLOSED_NOW)
        assert result.phase is StorePhase.OPEN  # effective
        assert cmd.sent[0][1].payload["mode"] == MODE_COOL

    async def test_setpoint_alone_in_closed_stays_off(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        usecase, cmd, _ = _build(
            awns, overrides=[_override("setpoint", payload={"target_temp_c": 20.0})]
        )
        await usecase.run_cycle("s1", now=CLOSED_NOW)
        assert [c.payload for _, c in cmd.sent] == [{"power": False}]


class TestShadowMode:
    async def test_shadow_never_sends_or_saves(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        usecase, cmd, state = _build(
            awns, shadow=True, readings={node_id: _obs_pair(OPEN_NOW, 23.0, 23.0)}
        )
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "SHADOW"
        assert cmd.sent == []
        assert state.save_count == 0


class TestPartialFailure:
    async def test_failed_zone_retries_next_tick(self):
        ok = _awn("홀", "IR:01", "SN:01")
        bad = _awn("창가", "IR:02", "SN:02")
        readings = {
            str(ok.sensor_node.id): _obs_pair(OPEN_NOW, 23.0, 23.0),
            str(bad.sensor_node.id): _obs_pair(OPEN_NOW, 23.0, 23.0),
        }
        usecase, cmd, state = _build(
            [ok, bad], readings=readings, fail_targets={"IR:02"}
        )
        await usecase.run_cycle("s1", now=OPEN_NOW)
        assert [c.target for _, c in cmd.sent] == ["IR:01"]

        # 실패 존은 desired 미확정 → 다음 틱 재시도
        next_now = OPEN_NOW + timedelta(minutes=5)
        readings[str(ok.sensor_node.id)] = _obs_pair(next_now, 23.0, 23.0)
        readings[str(bad.sensor_node.id)] = _obs_pair(next_now, 23.0, 23.0)
        usecase._command_service._fail_targets = set()  # 회복
        await usecase.run_cycle("s1", now=next_now)
        assert [c.target for _, c in cmd.sent] == ["IR:01", "IR:02"]


class TestKitchenClosedEntry:
    """codex 검증 P0-2/3, P1-10: CLOSED 진입·콜드스타트 시 주방 존 기준 OFF + OPEN 복귀 리셋."""

    def _kitchen_setup(self, state_repo=None):
        hall = _awn("홀", "IR:01", "SN:01")
        kitchen = _awn("주방", "IR:02", "SN:02")
        kitchen_node_id = str(kitchen.sensor_node.id)
        policy = _policy(
            parameters={"rule_control": {"kitchen_sensor_node_id": kitchen_node_id}}
        )
        usecase, cmd, state = _build(
            [hall, kitchen], policy=lambda: policy, readings={},
            state_repo=state_repo,
        )
        return usecase, cmd, state, hall, kitchen

    async def test_closed_entry_turns_kitchen_zone_off_too(self):
        """영업 중 COOL이던 주방 에어컨이 CLOSED 진입 엣지에 OFF를 받아야 한다."""
        usecase, cmd, state, hall, kitchen = self._kitchen_setup()
        usecase._reading_repo.by_node.update({
            str(hall.sensor_node.id): _obs_pair(OPEN_NOW, 23.0, 23.0),
            str(kitchen.sensor_node.id): _obs_pair(OPEN_NOW, 23.0, 23.0),
        })
        await usecase.run_cycle("s1", now=OPEN_NOW)  # OPEN — 둘 다 COOL(M)
        # 마감 후 첫 틱 (주방 온도 26 — FSM IDLE 조건)
        readings = usecase._reading_repo.by_node
        readings[str(hall.sensor_node.id)] = _obs_pair(CLOSED_NOW, 26.0, 26.0)
        readings[str(kitchen.sensor_node.id)] = _obs_pair(CLOSED_NOW, 26.0, 26.0)
        await usecase.run_cycle("s1", now=CLOSED_NOW)

        offs = [c.target for _, c in cmd.sent if c.payload == {"power": False}]
        assert "IR:02" in offs  # 주방도 OFF (기존 버그: COOL 유지 방치)
        assert "IR:01" in offs

    async def test_kitchen_cold_start_in_closed_sends_baseline_off(self):
        """상태 없음 + 주방 온도 < 28 → 기준 OFF 1회 (스펙 §5 콜드스타트)."""
        usecase, cmd, state, hall, kitchen = self._kitchen_setup()
        usecase._reading_repo.by_node[str(kitchen.sensor_node.id)] = _obs_pair(CLOSED_NOW, 26.0, 26.0)
        await usecase.run_cycle("s1", now=CLOSED_NOW)
        by_target = {c.target: c.payload for _, c in cmd.sent}
        assert by_target["IR:02"] == {"power": False}

    async def test_kitchen_fsm_engages_after_entry_off(self):
        """진입 OFF 후 다음 틱부터 FSM — 뜨거우면 COOLING 진입."""
        usecase, cmd, state, hall, kitchen = self._kitchen_setup()
        usecase._reading_repo.by_node[str(kitchen.sensor_node.id)] = _obs_pair(CLOSED_NOW, 29.0, 29.0)
        await usecase.run_cycle("s1", now=CLOSED_NOW)  # 진입 틱: 기준 OFF
        next_now = CLOSED_NOW + timedelta(minutes=5)
        usecase._reading_repo.by_node[str(kitchen.sensor_node.id)] = _obs_pair(next_now, 29.0, 29.0)
        await usecase.run_cycle("s1", now=next_now)
        assert cmd.sent[-1][1].payload == {
            "power": True, "mode": MODE_COOL, "temp": 22, "fan": FAN_HIGH,
        }

    async def test_leaving_closed_resets_kitchen_state(self):
        """OPEN 복귀 시 주방 FSM 상태(VENTING 타이머 등) 리셋 (P1-10)."""
        from app.core.domain.models.rule_control import (
            KitchenControlState, KitchenFsmPhase,
        )
        state_repo = _FakeStateRepo()
        usecase, cmd, state, hall, kitchen = self._kitchen_setup(state_repo=state_repo)
        usecase._reading_repo.by_node.update({
            str(hall.sensor_node.id): _obs_pair(OPEN_NOW, 23.0, 23.0),
            str(kitchen.sensor_node.id): _obs_pair(OPEN_NOW, 23.0, 23.0),
        })
        # 어제 밤 VENTING 중이던 상태를 주입
        from app.core.domain.models.rule_control import StoreRuleControlState, StorePhase
        state_repo.save("s1", StoreRuleControlState(
            phase=StorePhase.CLOSED,
            kitchen=KitchenControlState(
                phase=KitchenFsmPhase.VENTING,
                venting_until=OPEN_NOW + timedelta(hours=1),
            ),
        ))
        await usecase.run_cycle("s1", now=OPEN_NOW)
        saved = state_repo.load("s1")
        assert saved.kitchen.phase is KitchenFsmPhase.IDLE
        assert saved.kitchen.venting_until is None


class TestOverrideEdges:
    """codex 검증 P1-7/8: 오버라이드 시작·만료는 phase 엣지처럼 즉시 반영 (interval 우회)."""

    async def test_setpoint_expiry_applies_hold_immediately(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        override_repo = _FakeOverrideRepo(
            [_override("setpoint", payload={"target_temp_c": 20.0})]
        )
        readings = {node_id: _obs_pair(OPEN_NOW, 23.0, 23.0)}
        usecase, cmd, state = _build(awns, readings=readings)
        usecase._override_repo = override_repo
        await usecase.run_cycle("s1", now=OPEN_NOW)
        assert cmd.sent[-1][1].payload["temp"] == 20

        # 만료 (60초 뒤 — interval 300초 미경과)
        override_repo._active = []
        soon = OPEN_NOW + timedelta(seconds=60)
        readings[node_id] = _obs_pair(soon, 23.0, 23.0)
        await usecase.run_cycle("s1", now=soon)
        assert cmd.sent[-1][1].payload["temp"] == 23  # 즉시 HOLD 복귀

    async def test_off_expiry_resumes_control_immediately(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        override_repo = _FakeOverrideRepo([_override("off")])
        readings = {node_id: _obs_pair(OPEN_NOW, 23.0, 23.0)}
        usecase, cmd, state = _build(awns, readings=readings)
        usecase._override_repo = override_repo
        await usecase.run_cycle("s1", now=OPEN_NOW)
        assert cmd.sent[-1][1].payload == {"power": False}

        override_repo._active = []
        soon = OPEN_NOW + timedelta(seconds=60)
        readings[node_id] = _obs_pair(soon, 23.0, 23.0)
        await usecase.run_cycle("s1", now=soon)
        assert cmd.sent[-1][1].payload["mode"] == MODE_COOL  # 즉시 냉방 복귀


class TestPreconditions:
    """codex 검증 P0-6: 센서 미페어링 에어컨이 있으면 자동제어 미시작 (스펙 §2)."""

    async def test_aircon_without_sensor_node_means_not_configured(self):
        from app.core.domain.models.composite import AirconWithNodes
        broken = AirconWithNodes(aircon=_aircon("센서없음"), sensor_node=None, ir_node=_ir_node("IR:09"))
        ok = _awn("홀", "IR:01", "SN:01")
        usecase, cmd, _ = _build([ok, broken])
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "NOT_CONFIGURED"
        assert cmd.sent == []

    async def test_aircon_without_ir_node_means_not_configured(self):
        from app.core.domain.models.composite import AirconWithNodes
        broken = AirconWithNodes(aircon=_aircon("IR없음"), sensor_node=_sensor_node("SN:09"), ir_node=None)
        usecase, cmd, _ = _build([broken])
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "NOT_CONFIGURED"


class TestParameterValidation:
    """codex 검증 P1-11: 파라미터 상호검증 — 잘못된 정책이면 미시작."""

    async def test_rounded_temps_must_stay_distinct(self):
        bad = _policy().model_copy(update={
            "min_target_temp": Decimal("22.0"),
            "default_target_temp": Decimal("22.4"),  # round → 22 == L
            "max_target_temp": Decimal("24.0"),
        })
        usecase, cmd, _ = _build([_awn("홀", "IR:01", "SN:01")], policy=lambda: bad)
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "NOT_CONFIGURED"

    async def test_kitchen_thresholds_must_be_ordered(self):
        policy = _policy(parameters={"rule_control": {
            "kitchen_sensor_node_id": str(uuid4()),
            "kitchen_trigger_c": 25.0, "kitchen_stop_c": 28.0,  # stop > trigger 역전
        }})
        usecase, cmd, _ = _build([_awn("홀", "IR:01", "SN:01")], policy=lambda: policy)
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "NOT_CONFIGURED"

    async def test_deadband_out_of_range_rejected(self):
        bad = _policy().model_copy(update={"temperature_deadband_c": Decimal("-0.5")})
        usecase, cmd, _ = _build([_awn("홀", "IR:01", "SN:01")], policy=lambda: bad)
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "NOT_CONFIGURED"


class TestShadowContinuity:
    """codex 검증 P0-9: shadow는 발행·DB 저장 없이도 FSM 연속성을 유지해야 한다."""

    async def test_shadow_fsm_progresses_across_ticks(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        readings = {node_id: _obs_pair(OPEN_NOW, 23.8, 23.9)}
        usecase, cmd, state = _build(awns, shadow=True, readings=readings)

        await usecase.run_cycle("s1", now=OPEN_NOW)  # 콜드스타트 HOLD
        next_now = OPEN_NOW + timedelta(minutes=10)
        readings[node_id] = _obs_pair(next_now, 23.8, 23.9)
        await usecase.run_cycle("s1", now=next_now)  # HOLD→BOOST (in-memory)

        assert cmd.sent == []          # 발행 없음
        assert state.save_count == 0   # DB 저장 없음
        aid = str(awns[0].aircon.id)
        assert usecase._shadow_states["s1"].zones[aid].fsm.value == "BOOST"


class TestDashboardVisibility:
    """PR #48 회귀 방지: rule 명령은 device_commands에도 기록 (모바일·대시보드 가시성).

    runtime.command_logs(Loki)에만 남고 device_commands에 안 남으면
    "그라파나엔 보이는데 앱엔 안 보이는" 저장 위치 불일치가 재발한다.
    """

    async def test_emitted_command_is_recorded_to_device_commands(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        usecase, cmd, _ = _build(awns, readings={node_id: _obs_pair(OPEN_NOW, 23.0, 23.0)})
        await usecase.run_cycle("s1", now=OPEN_NOW)

        store_repo = usecase._store_repo
        assert len(store_repo.recorded_device_commands) == 1
        cmd_id, aircon_id, rec_node_id, hub_id, payload = store_repo.recorded_device_commands[0]
        assert aircon_id == awns[0].aircon.id
        assert rec_node_id == awns[0].ir_node.id
        assert hub_id == awns[0].ir_node.hub_id
        assert payload["mode"] == MODE_COOL and payload["temp"] == 23

    async def test_record_failure_does_not_break_cycle(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        usecase, cmd, _ = _build(awns, readings={node_id: _obs_pair(OPEN_NOW, 23.0, 23.0)})
        usecase._store_repo._fail_record = True
        result = await usecase.run_cycle("s1", now=OPEN_NOW)
        assert result.status == "OK"          # 관측용 best-effort — 제어는 계속
        assert len(cmd.sent) == 1             # IR 발행은 성공

    async def test_shadow_records_nothing(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        usecase, cmd, _ = _build(awns, shadow=True, readings={node_id: _obs_pair(OPEN_NOW, 23.0, 23.0)})
        await usecase.run_cycle("s1", now=OPEN_NOW)
        assert usecase._store_repo.recorded_device_commands == []


class TestLastOccupiedContinuity:
    """stores.last_occupied 갱신 유지 — 라이브(junhy) 버전과의 데이터 연속성."""

    async def test_open_saves_occupied_true(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        node_id = str(awns[0].sensor_node.id)
        usecase, cmd, _ = _build(awns, readings={node_id: _obs_pair(OPEN_NOW, 23.0, 23.0)})
        await usecase.run_cycle("s1", now=OPEN_NOW)
        assert usecase._store_repo.saved_last_occupied[-1] is True

    async def test_closed_saves_occupied_false(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        usecase, cmd, _ = _build(awns)
        await usecase.run_cycle("s1", now=CLOSED_NOW)
        assert usecase._store_repo.saved_last_occupied[-1] is False

    async def test_off_gate_saves_occupied_false(self):
        awns = [_awn("홀", "IR:01", "SN:01")]
        usecase, cmd, _ = _build(awns, overrides=[_override("off")])
        await usecase.run_cycle("s1", now=OPEN_NOW)
        assert usecase._store_repo.saved_last_occupied[-1] is False
