"""허브 명령 로그 — 그 허브의 명령을 매장 명령 로그와 같은 모양으로 준다. 설정 명령도 담긴다."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from uuid import UUID

import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.queries.get_hub_command_logs_usecase import GetHubCommandLogsUsecase
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandType
from app.core.ports.repositories.store_scope import ANY_STORE

HUB_ID = UUID("019701ce-0000-7000-8000-0000000000f1")
NODE_ID = UUID("019701ce-0000-7000-8000-0000000000f2")
NOW = datetime(2026, 11, 4, 3, 0, tzinfo=timezone.utc)


class _Hubs:
    def resolve(self, hub_id: str):
        if hub_id not in ("AA:BB:CC:DD:EE:01", str(HUB_ID)):
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        return SimpleNamespace(id=HUB_ID, mac_address="AA:BB:CC:DD:EE:01")


class _Commands:
    def __init__(self, commands: list[DeviceCommand]) -> None:
        self.commands = commands
        self.asked: list[dict] = []

    def find_all(self, *, store_id, hub_id, limit):
        self.asked.append({"store_id": store_id, "hub_id": hub_id, "limit": limit})
        return self.commands


def _setting(*, issued_at: datetime) -> DeviceCommand:
    return DeviceCommand.issue(
        command_type=CommandType.SET_INTERVAL,
        payload={"interval_sec": 60},
        source=CommandSource.MANUAL,
        now=issued_at,
        node_id=NODE_ID,
        hub_id=HUB_ID,
        member_id=UUID("019701ce-0000-7000-8000-0000000000f3"),
        store_id=UUID("019701ce-0000-7000-8000-0000000000f4"),
        cmd_id=3,
        ttl=timedelta(minutes=10),
    )


def test_a_hub_given_by_mac_reads_that_hubs_commands_across_stores() -> None:
    commands = _Commands([_setting(issued_at=NOW)])
    usecase = GetHubCommandLogsUsecase(_Hubs(), commands, clock=lambda: NOW)

    [log] = usecase.execute(hub_id="AA:BB:CC:DD:EE:01", limit=20)

    # 허브가 매장을 이미 정했으므로 매장으로 다시 거르지 않는다 — 허브를 옮긴 뒤에도 옛 명령이 보인다.
    assert commands.asked == [{"store_id": ANY_STORE, "hub_id": HUB_ID, "limit": 20}]
    # 에어컨이 없는 설정 명령도 같은 모양으로 나간다.
    assert (log.command_type, log.aircon_id, log.node_id, log.status) == (
        "SET_INTERVAL",
        None,
        str(NODE_ID),
        "PENDING",
    )


def test_expiry_is_judged_at_one_moment_from_the_clock() -> None:
    stale = _setting(issued_at=NOW - timedelta(minutes=30))
    usecase = GetHubCommandLogsUsecase(_Hubs(), _Commands([stale]), clock=lambda: NOW)

    [log] = usecase.execute(hub_id=str(HUB_ID), limit=50)

    assert log.status == "EXPIRED"


def test_an_unknown_hub_is_refused() -> None:
    usecase = GetHubCommandLogsUsecase(_Hubs(), _Commands([]), clock=lambda: NOW)

    with pytest.raises(AppException) as exc:
        usecase.execute(hub_id="FF:FF:FF:FF:FF:FF", limit=50)

    assert exc.value.error_code is DeviceErrorCode.HUB_NOT_FOUND
