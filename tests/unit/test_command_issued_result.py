"""장비 명령 발행 결과가 이름 있는 계약인지 재는 그물.

전에는 `dict` 였다. 키가 하나라도 이름 없는 자료구조는 명세에서 계약이 사라지고
오타·누락이 실행 시점까지 간다.
"""

import pytest
from pydantic import ValidationError

from app.core.application.device.result.command_issued_result import CommandIssuedResult
from app.core.ports.contracts.command import Command


def test_발행된_명령에서_식별자를_옮긴다():
    command = Command(target="AA:BB:CC:DD:EE:01", type="SET_INTERVAL", cmd_id=42)

    assert CommandIssuedResult.of(command).cmd_id == 42


def test_필드_이름이_외부_계약이다():
    # 대시보드가 `{ cmd_id: number }` 로 받는다. 이름이 바뀌면 화면이 조용히 깨진다.
    assert CommandIssuedResult(cmd_id=1).model_dump() == {"cmd_id": 1}


def test_바꿀_수_없다():
    result = CommandIssuedResult(cmd_id=1)

    with pytest.raises(ValidationError):
        result.cmd_id = 2


def test_미채번_센티널도_담긴다():
    # `0` 은 "아직 채번 안 됨" 이다. 여기서 막지 않는다 — 발행 전에 부른 것은 호출 순서
    # 문제이고, 그 규율은 `of` docstring 과 유즈케이스 절차 번호가 진다.
    assert CommandIssuedResult.of(Command(target="x", type="TEST")).cmd_id == 0
