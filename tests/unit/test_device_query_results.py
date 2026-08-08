"""조회 유즈케이스 둘이 **화면 모양을 스스로 조립하는지** 재는 그물.

전에는 라우터가 다 했다 — 시계를 읽고(`utc_now()`), 도메인에 만료 판정을 묻고
(`log.effective_status(now)`), 필드 열한 개를 손으로 나열해 응답 DTO 를 세웠다.
유즈케이스는 저장소 호출 한 줄이라 조율할 것이 없었다.

규약이 가르는 자리다 — Usecase §3 *"라우터는 이 반환을 응답 본문으로 그대로 통과시킨다"*,
그리고 *"시계를 누가 읽나"* 가 응용과 어댑터를 가르는 제일 선명한 축이다.

NOTE 응답 바이트는 안 바뀐다. wire 스냅샷 `dashboard_commands_logs`·
`dashboard_sensor_reading_logs` 가 그것을 잡는다 — 여기서는 **누가 조립하는가**를 잰다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.core.application.device.result.command_log_result import CommandLogResult
from app.core.application.device.result.sensor_reading_log_result import SensorReadingLogResult
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_type import CommandType

NOW = datetime(2026, 8, 5, 12, 0, tzinfo=timezone.utc)


def _command(**overrides) -> DeviceCommand:
    fields = {
        "id": uuid4(),
        "store_id": uuid4(),
        "command_type": CommandType.IR_SEND,
        "source": CommandSource.MANUAL,
        "status": CommandStatus.PENDING,
        "payload": {"power": True},
        "created_at": NOW,
        "expires_at": NOW + timedelta(seconds=30),
    }
    fields.update(overrides)
    return DeviceCommand(**fields)


class TestCommandLogResult:
    def test_만료_판정을_태워_담는다(self):
        # 저장값은 PENDING 인데 유효 시간이 지났다 — 화면에는 EXPIRED 로 보여야 한다.
        expired = _command(expires_at=NOW - timedelta(seconds=1))

        result = CommandLogResult.of(expired, now=NOW)

        assert result.status == CommandStatus.EXPIRED.value
        assert expired.status is CommandStatus.PENDING, "저장값을 건드리면 안 된다"

    def test_아직_안_지났으면_저장값_그대로다(self):
        result = CommandLogResult.of(_command(), now=NOW)

        assert result.status == CommandStatus.PENDING.value

    def test_판정_시각을_밖에서_받는다(self):
        # 유즈케이스가 시계를 읽어 내려보낸다 — Result 가 스스로 `now()` 를 부르면
        # 같은 목록의 항목마다 기준 시각이 미세하게 달라진다.
        import inspect

        assert "now" in inspect.signature(CommandLogResult.of).parameters


class TestSensorReadingLogResult:
    def test_뷰에서_화면_모양으로_옮긴다(self):
        from app.core.ports.contracts.telemetry import SensorReadingLogView

        view = SensorReadingLogView(
            id="r-1",
            node_id="n-1",
            temperature_c=24.5,
            humidity_percent=51.0,
            measured_at="2026-08-05T12:00:00Z",
            extra={"battery": 88},
        )

        result = SensorReadingLogResult.of(view)

        assert (result.id, result.temperature_c, result.extra) == ("r-1", 24.5, {"battery": 88})


class TestUsecasesAssemble:
    """유즈케이스가 Result 를 돌려주는지 — 저장소가 준 것을 그대로 흘리지 않는다."""

    def test_명령_로그가_Result_를_돌려준다(self):
        from app.core.application.device.queries.get_commands_logs_usecase import (
            GetCommandsLogsUsecase,
        )

        class _Repo:
            def find_all(self, *, store_id, limit, after=None):
                return [_command()]

        page = GetCommandsLogsUsecase(_Repo(), clock=lambda: NOW).execute(
            store_id=str(uuid4()), limit=50, cursor=None
        )

        items = page.items
        assert items and all(isinstance(i, CommandLogResult) for i in items)
        assert not any(isinstance(i, DeviceCommand) for i in items), "엔티티가 그대로 나간다"

    def test_센서_로그가_Result_를_돌려준다(self):
        from app.core.application.device.queries.get_sensor_reading_logs_usecase import (
            GetSensorReadingLogsUsecase,
        )
        from app.core.ports.contracts.telemetry import SensorReadingLogView

        view = SensorReadingLogView(
            id="r-1", node_id="n-1", temperature_c=24.0, measured_at="2026-08-05T12:00:00Z"
        )

        class _Repo:
            def find_sensor_readings(self, store_id, limit, after=None):
                return [view]

        page = GetSensorReadingLogsUsecase(_Repo()).execute(store_id=str(uuid4()), limit=100, cursor=None)

        assert page.items and all(isinstance(i, SensorReadingLogResult) for i in page.items)

    def test_목록_전체가_같은_시각으로_판정된다(self):
        """항목마다 시계를 읽으면 같은 페이지 안에서 만료 기준이 갈린다."""
        from app.core.application.device.queries.get_commands_logs_usecase import (
            GetCommandsLogsUsecase,
        )

        # 두 항목의 만료 시각이 그 사이에 놓이도록 잡는다.
        경계 = NOW + timedelta(seconds=1)

        class _Repo:
            def find_all(self, *, store_id, limit, after=None):
                return [_command(expires_at=경계), _command(expires_at=경계)]

        # **부를 때마다 흐르는 시계.** 고정 시계로는 이 그물이 아무것도 못 잰다 —
        # 항목마다 따로 읽어도 같은 값이 나오기 때문이다(2026-08-05 뮤테이션으로 확인).
        시각들 = iter([NOW, NOW + timedelta(seconds=2)])

        page = GetCommandsLogsUsecase(_Repo(), clock=lambda: next(시각들)).execute(
            store_id=str(uuid4()), limit=50, cursor=None
        )

        assert len({i.status for i in page.items}) == 1, (
            f"같은 페이지인데 판정이 갈렸다: {[i.status for i in page.items]}"
        )
