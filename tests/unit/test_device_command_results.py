"""설정 명령이 **dict 대신 결과 타입**으로 말하는지 재는 그물.

설정 여섯은 `SendDeviceSettingUsecase` 하나로 간다. 응답은 접수증(`CommandIssuedResult`)이고 키는
`cmd_id` 하나다 — 라우터가 내던 `{"cmd_id": n}` 과 같은 바이트다.
"""

import inspect
from datetime import datetime, timezone
from uuid import uuid4

from app.core.application.device.commands.send_device_setting_usecase import SendDeviceSettingUsecase
from app.core.application.device.result.command_issued_result import CommandIssuedResult
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums import CommandSource, CommandType


def test_설정_유스케이스는_접수증을_낸다():
    assert inspect.signature(SendDeviceSettingUsecase.execute).return_annotation is CommandIssuedResult


def test_접수증은_행의_번호_하나를_담는다():
    command = DeviceCommand.issue(
        command_type=CommandType.HUB_RESTART,
        payload={},
        source=CommandSource.MANUAL,
        now=datetime(2026, 11, 4, tzinfo=timezone.utc),
        member_id=uuid4(),
        hub_id=uuid4(),
        store_id=uuid4(),
        cmd_id=42,
    )

    assert CommandIssuedResult.of(command).model_dump() == {"cmd_id": 42}, (
        "키 이름이 외부 계약이다 — 라우터가 내던 바이트와 같아야 한다"
    )
