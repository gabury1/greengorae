"""`SendDeviceSettingUsecase` — 설정 명령 여섯을 한 길로: 허브 · 노드 확인 → 번호 → 기록 · 큐 → 감사.

응답은 「접수됨」이다. 번호는 기록할 때 정해져 응답에 늘 있다. 발행은 제어 워커가 한다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.commands.send_device_setting_usecase import SendDeviceSettingUsecase
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.enums import CommandSource, CommandStatus, CommandType
from app.core.domain.models.device.values.device_setting import HubStatus, NodeTest, ResetHub, SetInterval
from tests.conftest import FakeCommandNumberCounter

NOW = datetime(2026, 11, 4, 3, 0, tzinfo=timezone.utc)
HUB_ID = UUID("019701ce-0000-7000-8000-000000000e01")
NODE_ID = UUID("019701ce-0000-7000-8000-000000000e02")
STORE_ID = UUID("019701ce-0000-7000-8000-000000000e03")
MEMBER_ID = UUID("019701ce-0000-7000-8000-000000000e04")
HUB_MAC = "9E:1F:00:00:0E:01"
NODE_MAC = "9E:1F:00:00:0E:02"


class _Hubs:
    def resolve(self, hub_id: str):
        if hub_id in (str(HUB_ID), HUB_MAC):
            return SimpleNamespace(id=HUB_ID, mac_address=HUB_MAC, store_id=STORE_ID)
        raise AppException(DeviceErrorCode.HUB_NOT_FOUND)


class _Nodes:
    def resolve_node_on_hub(self, *, mac_address: str, hub_id: str):
        if mac_address != NODE_MAC:
            raise AppException(DeviceErrorCode.NODE_NOT_CONNECTED)
        return SimpleNamespace(id=NODE_ID, mac_address=NODE_MAC)


class _Dispatch:
    def __init__(self) -> None:
        self.dispatched = []

    async def dispatch(self, command):
        self.dispatched.append(command)
        return command


def _usecase(dispatch: _Dispatch) -> SendDeviceSettingUsecase:
    return SendDeviceSettingUsecase(
        hub_service=_Hubs(),
        node_service=_Nodes(),
        command_number_counter=FakeCommandNumberCounter(),
        command_dispatch_service=dispatch,
        clock=lambda: NOW,
    )


@pytest.fixture()
def admin() -> DashboardSession:
    return DashboardSession(member_id=str(MEMBER_ID), email="admin@example.com", is_platform_admin=True)


@pytest.mark.asyncio
async def test_a_node_setting_is_recorded_pending_with_its_target_and_number(admin) -> None:
    dispatch = _Dispatch()

    result = await _usecase(dispatch).execute(
        admin, str(HUB_ID), SetInterval(node_mac=NODE_MAC, interval_sec=60)
    )

    [command] = dispatch.dispatched
    assert command.command_type is CommandType.SET_INTERVAL
    assert command.status is CommandStatus.PENDING
    assert (command.node_id, command.hub_id, command.store_id) == (NODE_ID, HUB_ID, STORE_ID)
    assert (command.source, command.member_id) == (CommandSource.MANUAL, MEMBER_ID)
    assert command.payload["interval_sec"] == 60
    assert result.cmd_id == command.cmd_id == 1


@pytest.mark.asyncio
async def test_a_hub_setting_has_no_node(admin) -> None:
    dispatch = _Dispatch()

    await _usecase(dispatch).execute(admin, HUB_MAC, ResetHub())

    [command] = dispatch.dispatched
    assert (command.command_type, command.node_id, command.hub_id) == (CommandType.RESET_HUB, None, HUB_ID)


@pytest.mark.asyncio
async def test_numbers_go_up_per_hub(admin) -> None:
    usecase = _usecase(_Dispatch())

    first = await usecase.execute(admin, HUB_MAC, HubStatus())
    second = await usecase.execute(admin, HUB_MAC, NodeTest(node_mac=NODE_MAC, led=True))

    assert (first.cmd_id, second.cmd_id) == (1, 2)


@pytest.mark.asyncio
async def test_a_node_of_another_hub_is_refused_before_anything_is_recorded(admin) -> None:
    # 테스트 · 리셋도 형제 설정과 같은 문을 지난다.
    dispatch = _Dispatch()

    with pytest.raises(AppException) as exc:
        await _usecase(dispatch).execute(admin, HUB_MAC, NodeTest(node_mac="9E:1F:00:00:0E:FF"))

    assert exc.value.error_code is DeviceErrorCode.NODE_NOT_CONNECTED
    assert dispatch.dispatched == []


@pytest.mark.asyncio
async def test_an_invalid_value_is_refused_before_anything_is_recorded(admin) -> None:
    dispatch = _Dispatch()

    with pytest.raises(Exception):
        await _usecase(dispatch).execute(admin, HUB_MAC, SetInterval(node_mac=NODE_MAC, interval_sec=1))

    assert dispatch.dispatched == []


@pytest.mark.asyncio
async def test_each_setting_leaves_its_own_audit_line(admin, caplog) -> None:
    with caplog.at_level(logging.INFO):
        await _usecase(_Dispatch()).execute(admin, HUB_MAC, ResetHub())

    events = [getattr(r, "_obs", {}).get("event") for r in caplog.records]
    assert "hub_reset_commanded" in events
