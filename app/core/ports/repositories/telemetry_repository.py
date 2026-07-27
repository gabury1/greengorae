"""TelemetryRepository 포트 — 센서 원격측정·명령 로그(runtime 3테이블) 영속 계약.

목적: 센서 리포트 원본(runtime.sensor_reports)·도메인 시계열(sensor_readings) 쓰기와
      명령 로그(runtime.command_logs) 쓰기·조회·ACK 갱신을 God 저장소(SensorRepository)에서
      떼어내, telemetry가 자기 계약으로 소유하는 독립 driven 포트로 둔다.
주요 협력자:
  · 구현체 PostgresTelemetryRepository (outbound 어댑터).
  · ReportService — MQTT 리포트 저장·조회 도메인 서비스.
  · CommandService — cmd_id 채번·명령 로그 저장·ACK 갱신 도메인 서비스
    (device_commands ACK 갱신은 별도 계약이라 DeviceCommandRepository가 진다).
  · GetSensorReadingLogsUsecase — 대시보드 센서 측정 로그 조회.
"""

from typing import Protocol

from app.core.domain.models import CommandLog, SensorReportRecord
from app.core.ports.contracts.dashboard import SensorReadingLogView
from app.core.ports.contracts.sensor_report import SensorReport


class TelemetryRepository(Protocol):
    """센서 원격측정 쓰기·조회 + 명령 로그 쓰기·조회·ACK 갱신 계약."""

    def save_report(self, report: SensorReport) -> None: ...

    def save_sensor_reading(
        self,
        node_id,
        temperature,
        humidity,
        extra,
        measured_at,
    ) -> None:
        """public.sensor_readings에 도메인 시계열을 기록한다 (대시보드/알고리즘 조회용)."""
        ...

    def get_reports(self, limit: int = 100) -> list[SensorReportRecord]: ...

    def save_command_log(self, log: CommandLog) -> None: ...

    def get_max_cmd_id(self) -> int:
        """runtime.command_logs의 마지막 cmd_id (재시작 시 채번 이어가기용)."""
        ...

    def update_command_ack(self, hub_id: str, cmd_id: int, success: bool) -> None: ...

    def get_command_logs(self, hub_id: str, limit: int = 50) -> list[CommandLog]: ...

    def list_dashboard_sensor_reading_logs(
        self,
        store_id: str,
        limit: int = 100,
        cursor: str | None = None,  # 커서 기반 페이지네이션 — None이면 최신부터
    ) -> list[SensorReadingLogView]:
        """매장의 센서 측정 로그를 최신순으로 반환한다.

        Raises:
            AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND): store_id의
                매장이 존재하지 않을 때.
        """
        ...
