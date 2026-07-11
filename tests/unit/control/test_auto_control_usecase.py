# tests/unit/control/test_auto_control_usecase.py
"""AutoControlUsecase 단위 테스트.

사이클3 이후 시그니처:
  run_cycle(store_id, ambient_temperature, *, now: datetime)
  __init__(..., store_repo: SensorRepository, override_repo: ControlOverrideRepository)

FakeRepo들은 새 시그니처에 맞게 갱신. now는 고정 UTC datetime으로 주입.
"""
import pytest
from datetime import datetime, timezone
from uuid import uuid4

from app.core.application.control.auto_control_usecase import (
    AutoControlUsecase,
)
from app.core.adapters.outbound.in_memory_controller_state_repository import (
    InMemoryControllerStateRepository,
)
from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.models.device import Hub
from app.core.domain.models.schedule import (
    ControlOverride, OperatingHourGroup, OperatingSchedule, StoreSchedule,
)
from app.core.domain.services.control_mapping import ControlMappingConfig
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.hub_service import HubService
from app.core.domain.services.report_service import ReportService
from tests.unit.control.test_control_mapping import _aircon, _sensor_node

pytestmark = pytest.mark.asyncio

# Known hub ids and macs for the fakes
_HUB1_ID = uuid4()
_HUB2_ID = uuid4()
_HUB1_MAC = "HUBMAC-1"
_HUB2_MAC = "HUBMAC-2"

_NOW = datetime(2026, 7, 3, 10, 0, 0, tzinfo=timezone.utc)


def _ir_node(mac: str, hub_id=None):
    from app.core.domain.models.device import Node

    now = datetime.now(timezone.utc)
    return Node(id=uuid4(), hub_id=hub_id or _HUB1_ID, mac_address=mac, node_type="IR_NODE",
                firmware_version="1.0", status="ONLINE", created_at=now, updated_at=now)


def _fake_hub(hub_id, mac_address: str) -> Hub:
    now = datetime.now(timezone.utc)
    return Hub(
        id=hub_id,
        name="hub",
        mac_address=mac_address,
        created_at=now,
        updated_at=now,
    )


class _FakeDeviceRepo:
    def __init__(self, awns, hubs=None):
        self._awns = awns
        self._hubs = hubs or []

    def find_aircons_with_nodes(self, store_id):
        return self._awns

    def find_hubs_by_store(self, store_id):
        return self._hubs


class _Rec:
    def __init__(self, node_id, temperature):
        self.node_id = node_id
        self.temperature = temperature


class _FakeSensorRepo:
    def __init__(self, by_id):
        self._by_id = by_id

    def get_latest_by_node(self):
        return self._by_id


class _FakeCommandService:
    def __init__(self): self.sent = []   # list[(hub_mac, commands)]
    async def send_command(self, hub_id, commands): self.sent.append((hub_id, commands))


class _FakeStoreRepo:
    """SensorRepository 최소 Fake — get/save_last_occupied + get_store_schedule."""

    def __init__(self, last_occupied=None, schedule=None):
        self._last_occupied = last_occupied     # bool | None
        self._schedule = schedule or StoreSchedule()
        self.saved_last_occupied: list[bool] = []

    def get_last_occupied(self, store_id: str):
        return self._last_occupied

    def save_last_occupied(self, store_id: str, occupied: bool):
        self._last_occupied = occupied
        self.saved_last_occupied.append(occupied)

    def get_store_schedule(self, store_id: str):
        return self._schedule

    def record_rule_device_command(self, cmd_id, aircon_id, node_id, hub_id, payload):
        if not hasattr(self, "recorded_device_commands"):
            self.recorded_device_commands = []
        self.recorded_device_commands.append(
            {"cmd_id": cmd_id, "aircon_id": str(aircon_id), "payload": payload}
        )

    # 다른 SensorRepository 메서드는 이 테스트에서 호출 안 됨


class _FakeOverrideRepo:
    """ControlOverrideRepository 최소 Fake — transition_due_overrides + cancel + mark_done."""

    def __init__(self, active=None):
        self._active: list[ControlOverride] = active or []
        self.cancelled: list[str] = []
        self.marked_done: list[str] = []

    def transition_due_overrides(self, store_id, now):
        # 모두 active로 간주, newly_activated=[] (진입엣지 없음)
        return self._active, []

    def cancel(self, override_id: str):
        self.cancelled.append(override_id)
        return None

    def mark_done(self, override_id: str):
        self.marked_done.append(override_id)
        return None


def _cfg():
    return ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)


def _make_uc(device_repo, sensor_repo, state_repo, cmd, cfg,
             store_repo=None, override_repo=None):
    return AutoControlUsecase(
        aircon_service=AirconService(device_repo),
        hub_service=HubService(device_repo),
        report_service=ReportService(repo=sensor_repo, device_registration=None),
        state_repo=state_repo,
        command_service=cmd,
        config=cfg,
        store_repo=store_repo or _FakeStoreRepo(),
        override_repo=override_repo or _FakeOverrideRepo(),
    )


def _awn(name, sensor_mac, ir_mac, hub_id=None):
    return AirconWithNodes(aircon=_aircon(name), sensor_node=_sensor_node(sensor_mac),
                           ir_node=_ir_node(ir_mac, hub_id=hub_id or _HUB1_ID))


# ─────────────────────────────────────────────────────────────────────────────
# 기존 기능 테스트 (시그니처만 갱신)
# ─────────────────────────────────────────────────────────────────────────────

async def test_run_cycle_skips_when_no_aircons():
    uc = _make_uc(_FakeDeviceRepo([]), _FakeSensorRepo({}),
                  InMemoryControllerStateRepository(), _FakeCommandService(), _cfg())
    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)
    assert result.status == "SKIPPED_NO_AIRCONS"


async def test_run_cycle_skips_when_reading_missing():
    awns = [_awn("A", "S1", "I1")]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({})   # S1 온도 없음
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor,
                  InMemoryControllerStateRepository(), _FakeCommandService(), _cfg())
    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)
    assert result.status == "SKIPPED_MISSING_READING"


async def test_run_cycle_emits_one_command_per_aircon_and_persists_state():
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID), _awn("B", "S2", "I2", hub_id=_HUB2_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC), _fake_hub(_HUB2_ID, _HUB2_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0), "S2": _Rec("S2", 29.0)})
    state_repo = InMemoryControllerStateRepository()
    cmd = _FakeCommandService()

    # 영업 중으로 resolve되려면 occupied=True 스케줄 필요.
    # _FakeStoreRepo: last_occupied=None (첫 배포), schedule=기본(비어있음 → occupied=False).
    # occupied=False이고 last_occupied=None이면 엣지판정 보류 → 정상 트랙 계속.
    # 센서 온도 29°C > setpoint+inner_band(27°C) → 냉방 켜야 함 → decide가 ON 결정.
    store_repo = _FakeStoreRepo(last_occupied=None)
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor, state_repo, cmd, _cfg(),
                  store_repo=store_repo)

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)

    assert result.status == "OK"
    assert result.aircon_count == 2
    assert result.commands_sent == 2
    # 각 에어컨의 hub_mac으로 IR_SEND 1건씩
    assert len(cmd.sent) == 2
    sent_hub_ids = {hub_id for hub_id, _ in cmd.sent}
    assert sent_hub_ids == {_HUB1_MAC, _HUB2_MAC}, \
        f"send_command에 UUID가 전달됨 (hub mac이어야 함): {sent_hub_ids}"
    for hub_mac, commands in cmd.sent:
        assert len(commands) == 1
        assert commands[0].type == "IR_SEND"
        payload = commands[0].payload
        assert "power" in payload
        assert isinstance(payload["power"], bool), \
            f"power가 bool이 아님: {type(payload['power'])} = {payload['power']!r}"
        if payload["power"] is True:
            assert set(payload.keys()) == {"power", "mode", "temp"}, \
                f"ON payload에 예상치 못한 키: {payload.keys()}"
            assert payload["mode"] == 1, f"mode != 1(COOL): {payload['mode']}"
            assert isinstance(payload["temp"], int), \
                f"temp가 int가 아님: {type(payload['temp'])} = {payload['temp']}"
        else:
            assert payload == {"power": False}, f"OFF payload 구조 불일치: {payload}"
    assert state_repo.load("store-x") is not None


async def test_run_cycle_skips_aircon_when_hub_not_found():
    """허브가 find_hubs_by_store에 없으면 해당 에어컨 발행 skip, 나머지 OK."""
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID), _awn("B", "S2", "I2", hub_id=_HUB2_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0), "S2": _Rec("S2", 29.0)})
    cmd = _FakeCommandService()
    store_repo = _FakeStoreRepo(last_occupied=None)
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor,
                  InMemoryControllerStateRepository(), cmd, _cfg(),
                  store_repo=store_repo)

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)

    assert result.status == "OK"
    assert result.aircon_count == 2
    assert result.commands_sent == 1
    assert len(cmd.sent) == 1
    assert cmd.sent[0][0] == _HUB1_MAC


async def test_run_cycle_reuses_persisted_state_across_cycles():
    """두 번째 사이클이 첫 사이클 상태(excitation_buffer)를 이어받아 누적 증가.

    _NOW = 2026-07-03 10:00 UTC = 19:00 KST (금요일 isoweekday=5).
    영업 중(occupied=True) 스케줄을 주입해 두 사이클 모두 decide()에 도달하게 한다.

    선재 red 원인(2026-07-03):
      - 구 코드는 phase=PROBING 하드코딩 → _probe_cycle은 excitation_buffer를 갱신하지
        않아 cycle2의 len == cycle1의 len → 단언 실패.
      - 수정: build_initial_state → CONTROLLING 콜드스타트 + 테스트에 occupied=True 스케줄
        주입 → decide()가 CONTROLLING 경로를 타 excitation_buffer 누적.
    """
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    state_repo = InMemoryControllerStateRepository()

    # _NOW(KST 19:00 금요일)에 영업 중이 되도록 금요일(5) 09:00-23:00 스케줄 주입
    # → occupied=True로 resolve → 맞춤주기에서 early-return 없음
    friday_schedule = StoreSchedule(
        operating=OperatingSchedule(
            hours=[OperatingHourGroup(days=[5], open="09:00", close="23:00")]
        )
    )
    store_repo = _FakeStoreRepo(last_occupied=None, schedule=friday_schedule)
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor, state_repo,
                  _FakeCommandService(), _cfg(), store_repo=store_repo)

    await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)
    first = state_repo.load("store-x")
    await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)
    second = state_repo.load("store-x")

    # CONTROLLING 모드에서 excitation_buffer는 매 사이클 갱신된다.
    # cycle1 후 len >= 0, cycle2 후 len > cycle1 이어야 한다.
    assert second is not first, "두 번째 사이클이 새 state 객체를 저장하지 않음"
    assert len(second.excitation_buffer) > len(first.excitation_buffer), (
        f"excitation_buffer가 누적되지 않음: cycle1={len(first.excitation_buffer)}, "
        f"cycle2={len(second.excitation_buffer)} — 상태 캐리 실패 의심"
    )


# ─────────────────────────────────────────────────────────────────────────────
# 사이클3 신규: off 게이트 / 맞춤주기
# ─────────────────────────────────────────────────────────────────────────────

async def test_off_gate_steady_returns_without_emit():
    """off override steady(newly_activated=[]) + last_occupied=False → OFF_STEADY, 발행 0.

    C2 이후: steady 분기에서 last_occupied=False 이어야 OFF_STEADY. last_occupied=False는
    이전 진입엣지 tick에서 IR OFF 전량 성공 후 저장된 상태를 의미한다.
    """
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    cmd = _FakeCommandService()

    off_ov = ControlOverride(
        id=str(uuid4()),
        store_id="store-x",
        kind="off",
        payload=None,
        effective_from=_NOW,
        effective_until=None,
        status="active",
    )

    class _OffSteadyOverrideRepo(_FakeOverrideRepo):
        def transition_due_overrides(self, store_id, now):
            return [off_ov], []  # active 있지만 newly_activated 없음

    # C2: last_occupied=False여야 steady (이전 진입엣지에서 IR OFF 전량 성공)
    store_repo = _FakeStoreRepo(last_occupied=False)
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor,
                  InMemoryControllerStateRepository(), cmd, _cfg(),
                  store_repo=store_repo,
                  override_repo=_OffSteadyOverrideRepo())

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)
    assert result.status == "OFF_STEADY"
    assert len(cmd.sent) == 0


async def test_off_gate_entry_emits_off():
    """off override 진입엣지(newly_activated에 포함) → IR OFF 발행 + OFF_GATE."""
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    cmd = _FakeCommandService()

    off_ov = ControlOverride(
        id=str(uuid4()),
        store_id="store-x",
        kind="off",
        payload=None,
        effective_from=_NOW,
        effective_until=None,
        status="active",
    )

    class _OffEntryOverrideRepo(_FakeOverrideRepo):
        def transition_due_overrides(self, store_id, now):
            return [off_ov], [off_ov]  # 진입엣지

    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor,
                  InMemoryControllerStateRepository(), cmd, _cfg(),
                  override_repo=_OffEntryOverrideRepo())

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)
    assert result.status == "OFF_GATE"
    assert len(cmd.sent) == 1
    _, commands = cmd.sent[0]
    assert commands[0].payload == {"power": False}


async def test_reconcile_falling_edge_emits_off():
    """last_occupied=True, occupied=False → 하강엣지 → OFF 발행 + FELL_EDGE."""
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    cmd = _FakeCommandService()

    # last_occupied=True, schedule=빈 스케줄(occupied=False)
    store_repo = _FakeStoreRepo(last_occupied=True)
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor,
                  InMemoryControllerStateRepository(), cmd, _cfg(),
                  store_repo=store_repo)

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)
    assert result.status == "FELL_EDGE"
    assert len(cmd.sent) == 1
    _, commands = cmd.sent[0]
    assert commands[0].payload == {"power": False}
    # last_occupied 저장 확인
    assert store_repo.saved_last_occupied[-1] is False


async def test_reconcile_false_steady_no_emit():
    """last_occupied=False, occupied=False → false steady → 발행 없음 + FALSE_STEADY."""
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    cmd = _FakeCommandService()

    store_repo = _FakeStoreRepo(last_occupied=False)
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor,
                  InMemoryControllerStateRepository(), cmd, _cfg(),
                  store_repo=store_repo)

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)
    assert result.status == "FALSE_STEADY"
    assert len(cmd.sent) == 0


async def test_first_boot_null_last_occupied_continues():
    """last_occupied=None (첫 배포) → 엣지판정 보류, 정상 트랙 계속(OK)."""
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    cmd = _FakeCommandService()

    store_repo = _FakeStoreRepo(last_occupied=None)
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor,
                  InMemoryControllerStateRepository(), cmd, _cfg(),
                  store_repo=store_repo)

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)
    assert result.status == "OK"


# ─────────────────────────────────────────────────────────────────────────────
# 신규 회귀 테스트 (사이클3 보강)
# ─────────────────────────────────────────────────────────────────────────────

async def test_c1_leaked_probing_reset():
    """C1 회귀: state=PROBING인데 probe override 없으면 CONTROLLING 강제 리셋."""
    import dataclasses
    from greengorae_control.domain.types import ControllerPhase
    from app.core.domain.services.control_mapping import build_initial_state

    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    cmd = _FakeCommandService()

    # state를 PROBING으로 미리 저장
    state_repo = InMemoryControllerStateRepository()
    initial = build_initial_state(awns, _cfg())
    probing_state = dataclasses.replace(
        initial,
        phase=ControllerPhase.PROBING,
        probe_progress=__import__(
            "greengorae_control.domain.types", fromlist=["ProbeProgress"]
        ).ProbeProgress(step_index=0, cycles_in_step=3, trace=[], collected_steps=[], collected_decay=[]),
    )
    state_repo.save("store-x", probing_state)

    # probe override 없이 normal track 진입
    store_repo = _FakeStoreRepo(last_occupied=None)
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor, state_repo, cmd, _cfg(),
                  store_repo=store_repo, override_repo=_FakeOverrideRepo(active=[]))

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)

    # 정상 트랙 실행 → OK (PROBING이 CONTROLLING으로 리셋됐으므로 decide가 CONTROLLING 경로)
    assert result.status == "OK", f"C1 리셋 후 OK 예상: {result.status}"
    # 저장된 state가 CONTROLLING이어야 함
    saved = state_repo.load("store-x")
    assert saved is not None
    assert saved.phase == ControllerPhase.CONTROLLING, f"CONTROLLING 리셋 실패: {saved.phase}"


async def test_c2_off_steady_resend_when_last_occupied_not_false():
    """C2 회귀: off steady(newly_activated=[]) + last_occupied!=False → 재발행(OFF_GATE)."""
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    cmd = _FakeCommandService()

    off_ov = ControlOverride(
        id=str(uuid4()), store_id="store-x", kind="off",
        payload=None, effective_from=_NOW, effective_until=None, status="active",
    )

    class _OffSteadyRepo(_FakeOverrideRepo):
        def transition_due_overrides(self, store_id, now):
            return [off_ov], []  # active 있지만 newly_activated 없음 (steady)

    # last_occupied=None (진입엣지 tick에서 발행 부분실패 시뮬레이션)
    store_repo = _FakeStoreRepo(last_occupied=None)
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor,
                  InMemoryControllerStateRepository(), cmd, _cfg(),
                  store_repo=store_repo, override_repo=_OffSteadyRepo())

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)

    # C2: steady이지만 last_occupied!=False → IR OFF 재발행
    assert result.status == "OFF_GATE", f"C2 재발행 예상 OFF_GATE: {result.status}"
    assert len(cmd.sent) == 1
    _, commands = cmd.sent[0]
    assert commands[0].payload == {"power": False}


async def test_probe_graduation_marks_done():
    """P1-3 회귀: probe 졸업(PROBING→CONTROLLING) → override.mark_done 호출(cancelled 아님).
    P2-7: 졸업 강제 테스트 — probe_progress를 free-decay 말기로 미리 심고 1 tick 실행.
    """
    import dataclasses as _dc
    import numpy as np
    from greengorae_control.domain.types import ControllerPhase, ProbeProgress
    from greengorae_control.domain.probe_identification import ProbeStep
    from app.core.domain.services.control_mapping import build_initial_state

    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    cmd = _FakeCommandService()
    state_repo = InMemoryControllerStateRepository()

    # M=1, free-decay 말기 상태 구성:
    # step_index=1 (=M=1 → free-decay 구간), cycles_in_step=5 (=_FREE_DECAY_CYCLES-1)
    # 충분한 데이터를 심어 identify_from_probe confidence >= 0.3 보장
    probe_step = ProbeStep(
        excited_aircon=0,
        command_vector=np.array([1.5]),          # depression 1.5°C
        temperature_start=np.array([29.0]),
        temperature_end=np.array([27.0]),         # 2°C 강하
        ambient=31.0,
        dwell_minutes=90.0,                       # 18 cycles × 5 min
        temperature_at_t_early=np.array([28.0]),  # t=4min: 1°C 강하
        temperature_at_t_late=np.array([27.2]),   # t=19min: 1.8°C 강하
        t_early_minutes=4.0,
        t_late_minutes=19.0,
    )
    # free-decay trace: 5 entries (0..20min), 회복 27→29°C → cycles=5 tick에서 entry 추가 후 6개
    decay_trace = [
        (0.0,  np.array([27.0])),
        (5.0,  np.array([27.5])),
        (10.0, np.array([28.0])),
        (15.0, np.array([28.5])),
        (20.0, np.array([28.9])),
    ]
    pp = ProbeProgress(
        step_index=1,          # =M=1 → free-decay 구간
        cycles_in_step=5,      # =_FREE_DECAY_CYCLES-1=5 → 이번 tick에 졸업 시도
        trace=decay_trace,
        collected_steps=[probe_step],
        collected_decay=[],
    )
    initial = build_initial_state(awns, _cfg())
    probing_state = _dc.replace(initial, phase=ControllerPhase.PROBING, probe_progress=pp)
    state_repo.save("store-x", probing_state)

    # probe override active (newly_activated=[] → steady probe tick)
    probe_ov = ControlOverride(
        id=str(uuid4()), store_id="store-x", kind="probe",
        payload=None, effective_from=_NOW - __import__("datetime").timedelta(hours=2),
        effective_until=None, status="active",
    )

    class _ProbeActiveRepo(_FakeOverrideRepo):
        def transition_due_overrides(self, store_id, now):
            return [probe_ov], []  # steady probe, newly_activated=[]

    override_repo2 = _ProbeActiveRepo()
    store_repo = _FakeStoreRepo(last_occupied=False)
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor, state_repo, cmd, _cfg(),
                  store_repo=store_repo, override_repo=override_repo2)

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)

    assert result.status == "PROBE_TRACK"
    saved = state_repo.load("store-x")
    assert saved is not None
    # 졸업 발생 확인: state가 CONTROLLING이어야 함
    assert saved.phase == ControllerPhase.CONTROLLING, (
        f"졸업 후 CONTROLLING 예상: {saved.phase}. "
        f"confidence 미달이면 데이터 재검토 필요."
    )
    # mark_done 호출 확인 (cancelled 아님)
    assert probe_ov.id in override_repo2.marked_done, "mark_done이 호출되지 않음"
    assert probe_ov.id not in override_repo2.cancelled, "cancel이 잘못 호출됨"


async def test_probe_emit_failure_skips_state_save():
    """P2-6 회귀: probe 발행 부분실패(sent < reachable) → state 저장 보류."""
    import dataclasses as _dc
    from greengorae_control.domain.types import ControllerPhase, ProbeProgress
    from app.core.domain.services.control_mapping import build_initial_state

    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})

    # send_command가 항상 실패하는 command service
    class _FailingCommandService:
        def __init__(self): self.sent = []
        async def send_command(self, hub_mac, commands):
            raise RuntimeError("발행 실패 시뮬레이션")

    cmd = _FailingCommandService()
    state_repo = InMemoryControllerStateRepository()

    # probe 초기 상태 심기 (cycles_in_step=2)
    initial = build_initial_state(awns, _cfg())
    pp = ProbeProgress(step_index=0, cycles_in_step=2, trace=[], collected_steps=[], collected_decay=[])
    probing_state = _dc.replace(initial, phase=ControllerPhase.PROBING, probe_progress=pp)
    state_repo.save("store-x", probing_state)

    probe_ov = ControlOverride(
        id=str(uuid4()), store_id="store-x", kind="probe",
        payload=None, effective_from=_NOW, effective_until=None, status="active",
    )

    class _ProbeActiveRepo(_FakeOverrideRepo):
        def transition_due_overrides(self, store_id, now):
            return [probe_ov], []

    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor, state_repo, cmd, _cfg(),
                  store_repo=_FakeStoreRepo(last_occupied=False),
                  override_repo=_ProbeActiveRepo())

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)

    assert result.status == "PROBE_TRACK"
    # 발행 실패 → state 저장 보류: cycles_in_step이 2 그대로여야 함
    saved = state_repo.load("store-x")
    assert saved is not None
    assert saved.probe_progress is not None
    assert saved.probe_progress.cycles_in_step == 2, (
        f"발행 실패 시 state 저장 보류 실패: cycles={saved.probe_progress.cycles_in_step}"
    )


async def test_probe_graduation_saves_W_even_on_emit_failure():
    """★안전코어 회귀: 졸업틱 발행 부분실패에도 학습 W는 반드시 저장(+mark_done).

    구 순서(mark_done→emit→조건부 save)에선 졸업틱 발행 실패 시 override만 done 되고
    next_state(학습 W) 미저장 → 다음 틱 C1 가드가 prior(가짜 seed 대각)로 폴백해 W 소실.
    졸업틱은 발행 성공과 무관하게 W를 먼저 저장해야 한다(free-decay=전 AC OFF라 발행 영향 작음).
    """
    import dataclasses as _dc
    import datetime as _datetime

    import numpy as np
    from greengorae_control.domain.types import ControllerPhase, ProbeProgress
    from greengorae_control.domain.probe_identification import ProbeStep
    from app.core.domain.services.control_mapping import build_initial_state

    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})

    class _FailingCommandService:
        def __init__(self): self.sent = []
        async def send_command(self, hub_mac, commands):
            raise RuntimeError("졸업틱 발행 실패 시뮬레이션")

    cmd = _FailingCommandService()
    state_repo = InMemoryControllerStateRepository()

    # 졸업 강제: free-decay 말기(step_index=1=M, cycles_in_step=5) + 식별 데이터
    probe_step = ProbeStep(
        excited_aircon=0, command_vector=np.array([1.5]),
        temperature_start=np.array([29.0]), temperature_end=np.array([27.0]),
        ambient=31.0, dwell_minutes=90.0,
        temperature_at_t_early=np.array([28.0]), temperature_at_t_late=np.array([27.2]),
        t_early_minutes=4.0, t_late_minutes=19.0,
    )
    decay_trace = [(0.0, np.array([27.0])), (5.0, np.array([27.5])), (10.0, np.array([28.0])),
                   (15.0, np.array([28.5])), (20.0, np.array([28.9]))]
    pp = ProbeProgress(step_index=1, cycles_in_step=5, trace=decay_trace,
                       collected_steps=[probe_step], collected_decay=[])
    initial = build_initial_state(awns, _cfg())
    state_repo.save("store-x", _dc.replace(initial, phase=ControllerPhase.PROBING, probe_progress=pp))

    probe_ov = ControlOverride(
        id=str(uuid4()), store_id="store-x", kind="probe", payload=None,
        effective_from=_NOW - _datetime.timedelta(hours=2), effective_until=None, status="active",
    )

    class _ProbeActiveRepo(_FakeOverrideRepo):
        def transition_due_overrides(self, store_id, now):
            return [probe_ov], []

    override_repo2 = _ProbeActiveRepo()
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor, state_repo, cmd, _cfg(),
                  store_repo=_FakeStoreRepo(last_occupied=False), override_repo=override_repo2)

    result = await uc.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)

    assert result.status == "PROBE_TRACK"
    saved = state_repo.load("store-x")
    # ★발행 실패에도 졸업 W 저장: phase CONTROLLING + probe_progress None (구 순서면 PROBING로 남아 W 소실)
    assert saved.phase == ControllerPhase.CONTROLLING, (
        f"졸업틱 발행실패에도 학습 W 저장 필요: phase={saved.phase}"
    )
    assert saved.probe_progress is None
    assert probe_ov.id in override_repo2.marked_done


async def test_run_cycle_rebuilds_state_when_aircon_set_changes():
    """R2: 에어컨 구성 변경(1대→2대) 시 옛 state를 폐기하고 콜드스타트 — IndexError 방지 (2026-07-04 라이브 실증)."""
    # 1대 구성으로 state 생성
    awns_one = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    state_repo = InMemoryControllerStateRepository()
    uc1 = _make_uc(_FakeDeviceRepo(awns_one, hubs), _FakeSensorRepo({"S1": _Rec("S1", 29.0)}),
                   state_repo, _FakeCommandService(), _cfg())
    await uc1.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)
    assert len(state_repo.load("store-x").aircon_order) == 1

    # 2대 구성으로 같은 store tick — 옛 1대 state가 있어도 크래시 없이 재생성
    awns_two = [_awn("A", "S1", "I1", hub_id=_HUB1_ID), _awn("B", "S2", "I2", hub_id=_HUB1_ID)]
    cmd = _FakeCommandService()
    uc2 = _make_uc(_FakeDeviceRepo(awns_two, hubs),
                   _FakeSensorRepo({"S1": _Rec("S1", 29.0), "S2": _Rec("S2", 29.0)}),
                   state_repo, cmd, _cfg())
    result = await uc2.run_cycle("store-x", ambient_temperature=31.0, now=_NOW)

    assert result.status == "OK"
    assert result.commands_sent == 2  # IndexError 없이 2대 모두 발행
    assert len(state_repo.load("store-x").aircon_order) == 2
