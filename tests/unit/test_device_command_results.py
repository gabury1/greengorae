"""명령 갈래가 **dict 대신 결과 타입**으로 말하는지 재는 그물.

`SetInterval`·`SetProtocol` 은 2026-08-04 에 `CommandIssuedResult` 로 옮겼는데
리셋 둘과 테스트 하나가 남아 있었다 — 호출 0건인 경로라 눈에 안 띄었다. 규율 §2 가
"전송 타입을 dict 로 바꿔 넘기는 것도 같은 위반" 이라 적은 자리다.

NOTE 응답 바이트는 안 바뀐다. 리셋 둘의 dict 는 `{"cmd_id": n}` 이라 결과 타입의
   직렬화와 같고, 테스트 하나는 라우터가 조립하던 세 키를 유즈케이스로 옮겼을 뿐이다.
"""

import inspect

from app.core.application.device.commands.test_usecase import TestUsecase as _TestUsecase
from app.core.application.device.hub.hub_status_usecase import HubStatusUsecase
from app.core.application.device.hub.reset_hub_usecase import ResetHubUsecase
from app.core.application.device.node.reset_node_usecase import ResetNodeUsecase
from app.core.application.device.result.command_issued_result import CommandIssuedResult
from app.core.application.device.result.command_test_result import CommandTestResult


class TestReturnAnnotations:
    """`dict` 로 돌려주면 시그니처가 계약을 말하지 않는다."""

    def test_리셋_둘은_발행결과를_낸다(self):
        for usecase in (ResetHubUsecase, ResetNodeUsecase):
            got = inspect.signature(usecase.execute).return_annotation
            assert got is CommandIssuedResult, f"{usecase.__name__} 이 {got} 를 낸다"

    def test_테스트는_전용_결과를_낸다(self):
        assert inspect.signature(_TestUsecase.execute).return_annotation is CommandTestResult

    def test_허브상태는_돌려줄_것이_없다고_말한다(self):
        assert inspect.signature(HubStatusUsecase.execute).return_annotation is None


class TestCommandTestResult:
    """라우터가 조립하던 세 키가 결과 타입으로 옮겨왔다."""

    def test_에코백_세_키를_담는다(self):
        from app.core.ports.contracts.command import Command

        cmd = Command(target="AA:BB:CC:DD:EE:FF", type="TEST", payload={"led": True})
        object.__setattr__(cmd, "cmd_id", 42) if cmd.model_config.get("frozen") else None
        cmd.cmd_id = 42

        result = CommandTestResult.of(cmd, target="AA:BB:CC:DD:EE:FF", led=True)

        assert result.model_dump() == {
            "cmd_id": 42,
            "target": "AA:BB:CC:DD:EE:FF",
            "led": True,
        }, "키 이름이 외부 계약이다 — 라우터가 내던 바이트와 같아야 한다"
