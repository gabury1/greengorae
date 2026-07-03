from abc import ABC, abstractmethod
from typing import Optional

from app.core.ports.models import SensorReport
from app.core.domain.models import (
    DashboardCommandLog,
    DashboardManualControlRecords,
    DashboardManualControlTarget,
    DashboardSavingsEstimateInputs,
    DashboardSensorReadingLog,
    DashboardStoreDetail,
    DashboardStoreSummary,
    ComfortFeedback,
    MobileSettings,
    MobileTemperatureRange,
    MobileHomeSnapshot,
    MobileRecentEventSource,
    SensorReportRecord,
    CommandLog,
)


class SensorRepository(ABC):
    @abstractmethod
    def save_report(self, report: SensorReport) -> None: ...

    @abstractmethod
    def save_sensor_reading(self, node_id, temperature, humidity, extra, measured_at) -> None:
        """public.sensor_readings에 도메인 시계열을 기록한다 (대시보드/알고리즘 조회용)."""
        ...

    @abstractmethod
    def get_reports(self, limit: int = 100) -> list[SensorReportRecord]: ...

    @abstractmethod
    def get_latest_report(self) -> Optional[SensorReport]: ...

    @abstractmethod
    def get_latest_by_node(self) -> dict[str, SensorReportRecord]: ...

    @abstractmethod
    def save_command_log(self, log: CommandLog) -> None: ...

    @abstractmethod
    def get_max_cmd_id(self) -> int:
        """runtime.command_logs의 마지막 cmd_id (재시작 시 채번 이어가기용)."""
        ...

    @abstractmethod
    def update_command_ack(self, hub_id: str, cmd_id: int, success: bool) -> None: ...

    @abstractmethod
    def update_device_command_ack(self, hub_id: str, cmd_id: int, success: bool) -> None: ...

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
    def get_dashboard_savings_estimate_inputs(
        self,
        store_id: str,
        period: str,
    ) -> Optional[DashboardSavingsEstimateInputs]: ...

    @abstractmethod
    def get_dashboard_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> Optional[DashboardManualControlTarget]: ...

    @abstractmethod
    def create_dashboard_manual_control_records(
        self,
        store_id: str,
        aircon_id: str,
        member_id: str,
        payload: dict,
    ) -> DashboardManualControlRecords: ...

    @abstractmethod
    def mark_dashboard_device_command_failed(self, command_id: str, error_message: str) -> None: ...

    @abstractmethod
    def mark_dashboard_device_command_sent(self, command_id: str, mqtt_cmd_id: int) -> None: ...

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

    @abstractmethod
    def update_mobile_business_hours(
        self,
        store_id: str,
        business_hours: dict,
    ) -> Optional[dict]: ...

    @abstractmethod
    def list_mobile_recent_event_sources(self, store_id: str) -> list[MobileRecentEventSource]: ...

    @abstractmethod
    def get_mobile_home_snapshot(self, store_id: str) -> Optional[MobileHomeSnapshot]: ...
