from abc import ABC, abstractmethod
from typing import Optional

from app.core.ports.models import SensorReport
from app.core.domain.models import (
    DashboardCommandLog,
    DashboardSensorReadingLog,
    DashboardStoreDetail,
    DashboardStoreSummary,
    ComfortFeedback,
    MobileSettings,
    MobileTemperatureRange,
    SensorReportRecord,
    CommandLog,
)


class SensorRepository(ABC):
    @abstractmethod
    def save_report(self, report: SensorReport) -> None: ...

    @abstractmethod
    def get_reports(self, limit: int = 100) -> list[SensorReportRecord]: ...

    @abstractmethod
    def get_latest_report(self) -> Optional[SensorReport]: ...

    @abstractmethod
    def get_latest_by_node(self) -> dict[str, SensorReportRecord]: ...

    @abstractmethod
    def save_command_log(self, log: CommandLog) -> None: ...

    @abstractmethod
    def update_command_ack(self, hub_id: str, cmd_id: int, success: bool) -> None: ...

    @abstractmethod
    def get_command_logs(self, hub_id: str, limit: int = 50) -> list[CommandLog]: ...

    @abstractmethod
    def list_dashboard_store_summaries(self) -> list[DashboardStoreSummary]: ...

    @abstractmethod
    def get_dashboard_store_detail(self, store_id: str) -> Optional[DashboardStoreDetail]: ...

    @abstractmethod
    def list_dashboard_command_logs(
        self,
        store_id: str,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Optional[list[DashboardCommandLog]]: ...

    @abstractmethod
    def list_dashboard_sensor_reading_logs(
        self,
        store_id: str,
        limit: int = 100,
        cursor: str | None = None,
    ) -> Optional[list[DashboardSensorReadingLog]]: ...

    @abstractmethod
    def create_comfort_feedback(
        self,
        store_id: str,
        member_id: str,
        feedback_type: str,
    ) -> ComfortFeedback: ...

    @abstractmethod
    def get_mobile_settings(self, store_id: str) -> Optional[MobileSettings]: ...

    @abstractmethod
    def update_mobile_temperature_range(
        self,
        store_id: str,
        min_c: float,
        max_c: float,
    ) -> Optional[MobileTemperatureRange]: ...
