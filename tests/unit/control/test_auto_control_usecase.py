# tests/unit/control/test_auto_control_usecase.py
import pytest
from uuid import uuid4
from datetime import datetime, timezone

from app.core.application.control.auto_control_usecase import (
    AutoControlUsecase,
)
from app.core.adapters.outbound.in_memory_controller_state_repository import (
    InMemoryControllerStateRepository,
)
from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.models.device import Hub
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
    def __init__(self, by_id): self._by_id = by_id
    def get_latest_by_node(self): return self._by_id


class _FakeCommandService:
    def __init__(self): self.sent = []   # list[(hub_mac, commands)]
    async def send_command(self, hub_id, commands): self.sent.append((hub_id, commands))


def _cfg():
    return ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)


def _make_uc(device_repo, sensor_repo, state_repo, cmd, cfg):
    return AutoControlUsecase(
        aircon_service=AirconService(device_repo),
        hub_service=HubService(device_repo),
        report_service=ReportService(repo=sensor_repo, device_registration=None),
        state_repo=state_repo,
        command_service=cmd,
        config=cfg,
    )


def _awn(name, sensor_mac, ir_mac, hub_id=None):
    return AirconWithNodes(aircon=_aircon(name), sensor_node=_sensor_node(sensor_mac),
                           ir_node=_ir_node(ir_mac, hub_id=hub_id or _HUB1_ID))


async def test_run_cycle_skips_when_no_aircons():
    uc = _make_uc(_FakeDeviceRepo([]), _FakeSensorRepo({}),
                  InMemoryControllerStateRepository(), _FakeCommandService(), _cfg())
    result = await uc.run_cycle("store-x", ambient_temperature=31.0)
    assert result.status == "SKIPPED_NO_AIRCONS"


async def test_run_cycle_skips_when_reading_missing():
    awns = [_awn("A", "S1", "I1")]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({})   # S1 온도 없음
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor,
                  InMemoryControllerStateRepository(), _FakeCommandService(), _cfg())
    result = await uc.run_cycle("store-x", ambient_temperature=31.0)
    assert result.status == "SKIPPED_MISSING_READING"


async def test_run_cycle_emits_one_command_per_aircon_and_persists_state():
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID), _awn("B", "S2", "I2", hub_id=_HUB2_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC), _fake_hub(_HUB2_ID, _HUB2_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0), "S2": _Rec("S2", 29.0)})
    state_repo = InMemoryControllerStateRepository()
    cmd = _FakeCommandService()
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor, state_repo, cmd, _cfg())

    result = await uc.run_cycle("store-x", ambient_temperature=31.0)

    assert result.status == "OK"
    assert result.aircon_count == 2
    assert result.commands_sent == 2
    # 각 에어컨의 hub_mac으로 IR_SEND 1건씩
    assert len(cmd.sent) == 2
    # hub 식별자가 UUID가 아닌 MAC 주소여야 한다
    sent_hub_ids = {hub_id for hub_id, _ in cmd.sent}
    assert sent_hub_ids == {_HUB1_MAC, _HUB2_MAC}, \
        f"send_command에 UUID가 전달됨 (hub mac이어야 함): {sent_hub_ids}"
    for hub_mac, commands in cmd.sent:
        assert len(commands) == 1
        assert commands[0].type == "IR_SEND"
        payload = commands[0].payload
        assert "power" in payload
        # TG-140: power는 문자열 "ON"/"OFF"가 아니라 펌웨어 계약 bool.
        assert isinstance(payload["power"], bool), \
            f"power가 bool이 아님: {type(payload['power'])} = {payload['power']!r}"
        if payload["power"] is True:
            # ON 페이로드: 정확히 power/mode/temp 3개 키, mode=1(냉방·uint), temp는 정수
            assert set(payload.keys()) == {"power", "mode", "temp"}, \
                f"ON payload에 예상치 못한 키: {payload.keys()}"
            assert payload["mode"] == 1, f"mode != 1(COOL): {payload['mode']}"
            assert isinstance(payload["temp"], int), \
                f"temp가 int가 아님: {type(payload['temp'])} = {payload['temp']}"
        else:
            # OFF 페이로드: 정확히 {"power": False} 1개 키
            assert payload == {"power": False}, \
                f"OFF payload 구조 불일치: {payload}"
    # 상태가 다음 사이클용으로 저장됐는지
    assert state_repo.load("store-x") is not None


async def test_run_cycle_skips_aircon_when_hub_not_found():
    """허브가 find_hubs_by_store에 없으면 해당 에어컨 발행 skip, 나머지 OK."""
    # I1은 HUB1 → 허브 있음, I2는 HUB2 → 허브 없음(find_hubs_by_store에서 반환 안 됨)
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID), _awn("B", "S2", "I2", hub_id=_HUB2_ID)]
    # HUB2를 반환하지 않음 → hub_mac 조회 실패 → skip
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0), "S2": _Rec("S2", 29.0)})
    cmd = _FakeCommandService()
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor,
                  InMemoryControllerStateRepository(), cmd, _cfg())

    result = await uc.run_cycle("store-x", ambient_temperature=31.0)

    # 사이클 자체는 성공
    assert result.status == "OK"
    assert result.aircon_count == 2
    # HUB2 에어컨은 skip → 1개만 발행
    assert result.commands_sent == 1
    assert len(cmd.sent) == 1
    assert cmd.sent[0][0] == _HUB1_MAC


async def test_run_cycle_reuses_persisted_state_across_cycles():
    awns = [_awn("A", "S1", "I1", hub_id=_HUB1_ID)]
    hubs = [_fake_hub(_HUB1_ID, _HUB1_MAC)]
    sensor = _FakeSensorRepo({"S1": _Rec("S1", 29.0)})
    state_repo = InMemoryControllerStateRepository()
    uc = _make_uc(_FakeDeviceRepo(awns, hubs), sensor, state_repo,
                  _FakeCommandService(), _cfg())

    await uc.run_cycle("store-x", ambient_temperature=31.0)
    first = state_repo.load("store-x")
    await uc.run_cycle("store-x", ambient_temperature=31.0)
    second = state_repo.load("store-x")

    # 두 번째 사이클이 첫 사이클 상태를 이어받아 갱신했음을 행동적으로 검증:
    # excitation_buffer는 매 사이클마다 최근 command 벡터가 1개씩 누적되므로,
    # 상태를 재사용하면 사이클 2 이후 len > 사이클 1 이후 len 이어야 한다.
    assert second is not first
    assert len(second.excitation_buffer) > len(first.excitation_buffer), (
        f"excitation_buffer가 누적되지 않음: cycle1={len(first.excitation_buffer)}, "
        f"cycle2={len(second.excitation_buffer)} — 상태 캐리 실패 의심"
    )
