"""device usecase 들이 돌려주는 Result 모음 — 클래스 하나에 파일 하나.

여기 오는 기준은 **돌려주는 usecase 가 둘 이상**이라는 것 하나다.
`CommandIssuedResult` 는 `set-interval`·`set-protocol` 둘이, `AirconDetailResult` 는
에어컨 등록·수정 둘이, `HubDetailResult` 는 허브 등록·목록·미등록목록 셋이 돌려준다.
"""

from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.application.device.result.command_issued_result import CommandIssuedResult
from app.core.application.device.result.command_test_result import CommandTestResult
from app.core.application.device.result.command_log_result import (
    CommandLogResult,
    CommandLogsPageResult,
)
from app.core.application.device.result.composite_result import (
    AirconWithNodesResult,
    HubWithNodesResult,
)
from app.core.application.device.result.sensor_reading_log_result import (
    SensorReadingLogResult,
    SensorReadingLogsPageResult,
)
from app.core.application.device.result.hub_detail_result import HubDetailResult
from app.core.application.device.result.node_detail_result import NodeDetailResult

__all__ = [
    "AirconDetailResult",
    "AirconWithNodesResult",
    "CommandIssuedResult",
    "CommandLogResult",
    "CommandLogsPageResult",
    "CommandTestResult",
    "HubDetailResult",
    "HubWithNodesResult",
    "NodeDetailResult",
    "SensorReadingLogResult",
    "SensorReadingLogsPageResult",
]
