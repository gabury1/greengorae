"""RuleAutoControlUsecase 통합 테스트 — phase별 발행 명령 검증."""
import pytest
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from uuid import uuid4

from app.common.config import Settings
from app.core.application.control.junhy_rule_auto_control_usecase import RuleAutoControlUsecase
from app.core.adapters.outbound.junhy_in_memory_rule_control_state_repository import (
    InMemoryRuleControlStateRepository,
)
from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.models.device import Node
from app.core.domain.models.schedule import (
    ControlOverride, OperatingHourGroup, OperatingSchedule, StoreSchedule,
)
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.hub_service import HubService
from app.core.domain.services.report_service import ReportService
from tests.unit.control.test_control_mapping import _aircon
from tests.unit.control.test_auto_control_usecase import (
    _FakeDeviceRepo, _FakeSensorRepo, _FakeCommandService, _FakeStoreRepo,
    _FakeOverrideRepo, _fake_hub, _Rec, _HUB1_ID, _HUB1_MAC,
)

pytestmark = pytest.mark.asyncio
KST = ZoneInfo("Asia/Seoul")

KITCHEN_MAC = "44:B1:76:19:A4:A6"
HALL_MAC = "44:B1:76:17:0D:2A"


def _node(mac, node_type):
    now = datetime.now(timezone.utc)
    return Node(id=uuid4(), hub_id=_HUB1_ID, mac_address=mac, node_type=node_type,
                firmware_version="1.0", status="ONLINE", created_at=now, updated_at=now)


def _awn(name, sensor_mac, ir_mac):
    return AirconWithNodes(
        aircon=_aircon(name),
        sensor_node=_node(sensor_mac, "SENSOR_NODE"),
        ir_node=_node(ir_mac, "IR_NODE"),
    )


_WEEKDAY_SCHED = StoreSchedule(
    operating=OperatingSchedule(
        hours=[OperatingHourGroup(days=[1, 2, 3, 4, 5], open="07:00", close="20:00")],
    ),
)


def _at(hh, mm, day=13):  # 2026-07-13 = 월요일
    return datetime(2026, 7, day, hh, mm, tzinfo=KST).astimezone(timezone.utc)


def _recs(temps: dict):
    return {mac: _Rec(mac, t) for mac, t in temps.items()}


def _make_uc(awns, readings, store_repo, override_repo=None):
    device = _FakeDeviceRepo(awns, [_fake_hub(_HUB1_ID, _HUB1_MAC)])
    cmd = _FakeCommandService()
    uc = RuleAutoControlUsecase(
        aircon_service=AirconService(device),
        hub_service=HubService(device),
        report_service=ReportService(repo=_FakeSensorRepo(_recs(readings))),
        command_service=cmd,
        store_repo=store_repo,
        override_repo=override_repo or _FakeOverrideRepo(),
        rule_state_repo=InMemoryRuleControlStateRepository(),
        settings=Settings(),
    )
    return uc, cmd


def _payloads(cmd):
    return [c.payload for (_hub, cmds) in cmd.sent for c in cmds]


async def test_pre_open_emits_cool_both():
    awns = [_awn("주방", KITCHEN_MAC, "IR-K"), _awn("홀", HALL_MAC, "IR-H")]
    store = _FakeStoreRepo(schedule=_WEEKDAY_SCHED)
    uc, cmd = _make_uc(awns, {}, store)
    r = await uc.run_cycle("s1", 31.0, now=_at(6, 55))  # 오픈 10분전
    assert r.commands_sent == 2
    for p in _payloads(cmd):
        assert p["power"] is True and p["mode"] == 1  # COOL


async def test_open_band_cools_when_hot_and_holds_in_band():
    awns = [_awn("홀", HALL_MAC, "IR-H")]
    store = _FakeStoreRepo(schedule=_WEEKDAY_SCHED)
    # 1틱: 콜드스타트 → COOL. 2틱: 밴드안(23) → 관망(발행0).
    uc, cmd = _make_uc(awns, {HALL_MAC: 25.0}, store)
    await uc.run_cycle("s1", 31.0, now=_at(12, 0))     # 콜드스타트 COOL
    n1 = len(cmd.sent)
    assert n1 == 1
    # 온도 밴드 안으로: setpoint 24 ± deadband 1 = (23,25) → 24는 관망
    uc.report_service = ReportService(repo=_FakeSensorRepo(_recs({HALL_MAC: 24.0})))
    await uc.run_cycle("s1", 31.0, now=_at(12, 1))
    assert len(cmd.sent) == n1  # 발행 없음(관망)


async def test_closed_kitchen_overheat_cools_hall_off():
    awns = [_awn("주방", KITCHEN_MAC, "IR-K"), _awn("홀", HALL_MAC, "IR-H")]
    store = _FakeStoreRepo(schedule=_WEEKDAY_SCHED)
    uc, cmd = _make_uc(awns, {KITCHEN_MAC: 29.0, HALL_MAC: 27.0}, store)
    r = await uc.run_cycle("s1", 31.0, now=_at(22, 0))  # 마감 후 CLOSED
    payloads = _payloads(cmd)
    # 주방: COOL 22 HIGH(fan=3), 홀: OFF(power False)
    kitchen = [p for p in payloads if p.get("mode") == 1 and p.get("temp") == 22]
    hall_off = [p for p in payloads if p.get("power") is False]
    assert len(kitchen) == 1 and kitchen[0]["fan"] == 3
    assert len(hall_off) == 1


async def test_records_device_command_for_dashboard_visibility():
    # rule 명령이 device_commands에 aircon_id·mqtt_cmd_id와 함께 기록돼야 대시보드에 뜬다
    awns = [_awn("홀", HALL_MAC, "IR-H")]
    store = _FakeStoreRepo(schedule=_WEEKDAY_SCHED)
    uc, cmd = _make_uc(awns, {}, store)
    await uc.run_cycle("s1", 31.0, now=_at(6, 55))  # PRE_OPEN → COOL 발행
    rec = getattr(store, "recorded_device_commands", [])
    assert len(rec) == 1
    assert rec[0]["aircon_id"] == str(awns[0].aircon.id)
    assert rec[0]["payload"]["mode"] == 1  # COOL, dashboard payload


async def test_off_override_turns_all_off():
    awns = [_awn("주방", KITCHEN_MAC, "IR-K"), _awn("홀", HALL_MAC, "IR-H")]
    store = _FakeStoreRepo(schedule=_WEEKDAY_SCHED)
    now = _at(12, 0)
    ov = ControlOverride(
        id=str(uuid4()), store_id=str(uuid4()), kind="off", status="active",
        effective_from=now, effective_until=None, payload=None,
    )
    uc, cmd = _make_uc(awns, {KITCHEN_MAC: 29.0, HALL_MAC: 25.0}, store,
                       override_repo=_FakeOverrideRepo(active=[ov]))
    r = await uc.run_cycle("s1", 31.0, now=now)
    assert r.status == "OFF_GATE"
    assert all(p["power"] is False for p in _payloads(cmd))
