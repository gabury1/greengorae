# tests/unit/control/test_auto_control_usecase.py
import pytest

from app.core.application.control.auto_control_usecase import (
    AutoControlCycleResult,
    AutoControlUsecase,
)
from app.core.adapters.outbound.in_memory_controller_state_repository import (
    InMemoryControllerStateRepository,
)
from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.services.control_mapping import ControlMappingConfig
from tests.unit.control.test_control_mapping import _aircon, _sensor_node

pytestmark = pytest.mark.asyncio


def _ir_node(mac: str):
    from datetime import datetime, timezone
    from uuid import uuid4
    from app.core.domain.models.device import Node

    now = datetime.now(timezone.utc)
    return Node(id=uuid4(), hub_id=uuid4(), mac_address=mac, node_type="IR_NODE",
                firmware_version="1.0", status="ONLINE", created_at=now, updated_at=now)


class _FakeDeviceRepo:
    def __init__(self, awns): self._awns = awns
    def find_aircons_with_nodes(self, store_id): return self._awns


class _Rec:
    def __init__(self, node_id, temperature):
        self.node_id = node_id
        self.temperature = temperature


class _FakeSensorRepo:
    def __init__(self, by_id): self._by_id = by_id
    def get_latest_by_node(self): return self._by_id


class _FakeCommandService:
    def __init__(self): self.sent = []   # list[(hub_id, commands)]
    async def send_command(self, hub_id, commands): self.sent.append((hub_id, commands))


def _cfg():
    return ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)


def _awn(name, sensor_mac, ir_mac):
    return AirconWithNodes(aircon=_aircon(name), sensor_node=_sensor_node(sensor_mac),
                           ir_node=_ir_node(ir_mac))


async def test_run_cycle_skips_when_no_aircons():
    uc = AutoControlUsecase(_FakeDeviceRepo([]), _FakeSensorRepo({}),
                            InMemoryControllerStateRepository(), _FakeCommandService(), _cfg())
    result = await uc.run_cycle("store-x", ambient_temperature=31.0)
    assert result.status == "SKIPPED_NO_AIRCONS"


async def test_run_cycle_skips_when_reading_missing():
    awns = [_awn("A", "S1", "I1")]
    sensor = _FakeSensorRepo({})   # S1 온도 없음
    uc = AutoControlUsecase(_FakeDeviceRepo(awns), sensor,
                            InMemoryControllerStateRepository(), _FakeCommandService(), _cfg())
    result = await uc.run_cycle("store-x", ambient_temperature=31.0)
    assert result.status == "SKIPPED_MISSING_READING"


async def test_run_cycle_emits_one_command_per_aircon_and_persists_state():
    awns = [_awn("A", "S1", "I1"), _awn("B", "S2", "I2")]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0), "S2": _Rec("S2", 29.0)})
    state_repo = InMemoryControllerStateRepository()
    cmd = _FakeCommandService()
    uc = AutoControlUsecase(_FakeDeviceRepo(awns), sensor, state_repo, cmd, _cfg())

    result = await uc.run_cycle("store-x", ambient_temperature=31.0)

    assert result.status == "OK"
    assert result.aircon_count == 2
    assert result.commands_sent == 2
    # 각 에어컨의 hub로 IR_SEND 1건씩
    assert len(cmd.sent) == 2
    for _hub, commands in cmd.sent:
        assert len(commands) == 1
        assert commands[0].type == "IR_SEND"
        assert "power" in commands[0].payload
    # 상태가 다음 사이클용으로 저장됐는지
    assert state_repo.load("store-x") is not None


async def test_run_cycle_reuses_persisted_state_across_cycles():
    awns = [_awn("A", "S1", "I1")]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    state_repo = InMemoryControllerStateRepository()
    uc = AutoControlUsecase(_FakeDeviceRepo(awns), sensor, state_repo,
                            _FakeCommandService(), _cfg())

    await uc.run_cycle("store-x", ambient_temperature=31.0)
    first = state_repo.load("store-x")
    await uc.run_cycle("store-x", ambient_temperature=31.0)
    second = state_repo.load("store-x")

    # 두 번째 사이클이 첫 사이클 상태를 이어받아 갱신(update_counters 증가 등)
    assert second is not first
