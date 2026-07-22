"""SensorRepository 포트 — 아직 도메인별 포트로 떼어내지 않은 잔여 영속화 계약.

핵심 책임:
- 센서 리포트/시계열, 명령 로그, ACK 갱신 등 제어 파이프라인의 쓰기·조회 계약
- 대시보드(웹)·모바일 앱이 요구하는 명령/센서/절감/쾌적 조회 계약
- 존별 온도 상태 조회 계약

주요 협력자(도메인 타입만 사용):
- app.core.ports.models.SensorReport (포트 경계 DTO)
- app.core.domain.models.* (Dashboard*/Mobile*/Comfort/Command/SensorReport 레코드)
구현체(Postgres 등 outbound 어댑터)가 이 ABC를 상속해 실제 SQL을 채운다.
매장(stores) 계약은 이 포트가 아니라 app.core.ports.repositories.store_repository 에 있다.
"""

from abc import ABC, abstractmethod
from typing import Any, Optional

from app.core.ports.models import SensorReport
from app.core.domain.models import (
    DashboardCommandLog,
    DashboardManualControlRecords,
    DashboardManualControlTarget,
    DashboardSavingsEstimateInputs,
    DashboardSensorReadingLog,
    ComfortFeedback,
    MobileRecentEventSource,
    SensorReportRecord,
    CommandLog,
)


class SensorRepository(ABC):
    @abstractmethod
    def save_report(self, report: SensorReport) -> None: ...

    @abstractmethod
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

    @abstractmethod
    def get_reports(self, limit: int = 100) -> list[SensorReportRecord]: ...

    @abstractmethod
    def save_command_log(self, log: CommandLog) -> None: ...

    @abstractmethod
    def get_max_cmd_id(self) -> int:
        """runtime.command_logs의 마지막 cmd_id (재시작 시 채번 이어가기용)."""
        ...

    @abstractmethod
    def update_command_ack(self, hub_id: str, cmd_id: int, success: bool) -> None: ...

    @abstractmethod
    def update_device_command_ack(
        self,
        hub_id: str,
        cmd_id: int,
        success: bool,
    ) -> None: ...

    # 유일한 non-abstract 메서드: 기본 no-op 구현을 두어 관측용 부가기능을 옵셔널로 만든다.
    # 계약은 여전히 포트에 있되, 이 기록을 못/안 하는 어댑터도 ABC를 만족할 수 있게 한 것.
    def record_rule_device_command(
        self,
        cmd_id: int,
        aircon_id,
        node_id,
        hub_id,
        payload: dict,
    ) -> None:
        """규칙 자동제어 명령을 device_commands에 기록(대시보드 명령뷰 가시성).

        기본 no-op — 관측용 best-effort. Postgres 구현체가 override.
        """
        return None

    @abstractmethod
    def get_command_logs(self, hub_id: str, limit: int = 50) -> list[CommandLog]: ...

    @abstractmethod
    def list_dashboard_command_logs(
        self,
        store_id: str,
        limit: int = 50,
        cursor: str | None = None,  # 커서 기반 페이지네이션 — None이면 최신부터
    ) -> list[DashboardCommandLog]: ...

    @abstractmethod
    def list_dashboard_sensor_reading_logs(
        self,
        store_id: str,
        limit: int = 100,
        cursor: str | None = None,
    ) -> list[DashboardSensorReadingLog]: ...

    @abstractmethod
    def get_dashboard_savings_estimate_inputs(
        self,
        store_id: str,
        period: str,
    ) -> DashboardSavingsEstimateInputs: ...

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
    def mark_dashboard_device_command_failed(
        self,
        command_id: str,
        error_message: str,
    ) -> None: ...

    @abstractmethod
    def mark_dashboard_device_command_sent(
        self,
        command_id: str,
        mqtt_cmd_id: int,
    ) -> None: ...

    @abstractmethod
    def create_comfort_feedback(
        self,
        store_id: str,
        member_id: str,
        feedback_type: str,
    ) -> ComfortFeedback: ...

    @abstractmethod
    def list_mobile_recent_event_sources(self, store_id: str) -> list[MobileRecentEventSource]: ...

    @abstractmethod
    def get_store_zone_temperatures(
        self,
        store_id: str,
    ) -> list[dict[str, Any]]:
        """매장 에어컨별 최신 온도 반환. 항목: {"name": str, "temp": float}.
        센서 리딩이 없는 에어컨은 목록에서 제외.
        """
        ...
