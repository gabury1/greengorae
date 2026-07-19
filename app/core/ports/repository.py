#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Ports · 계약   [폴더: ports]
# 왜 이 레이어인가: 도메인/애플리케이션이 "영속화가 필요하다"고 선언하는 저장소 인터페이스(ABC)를
#   정의만 한다 — SQL·Postgres·ORM 같은 구현은 전혀 없다. 센서 리포트·명령 로그·대시보드/모바일
#   조회·스케줄·재실 상태를 저장/조회하는 계약을 도메인 타입으로 서명한다.
#   이 추상이 곧 의존성 역전의 축: 도메인은 이 포트만 알고, 실제 DB 어댑터는 이걸 구현한다.
# 의존 규칙: ports는 순수 계약 — domain 타입만 import, 바깥(adapters/fastapi/sqlalchemy)은 절대 참조 금지.
# 경계 점검: ✅ import는 abc·typing(표준)과 app.core.ports.models·app.core.domain.models·domain.schedule뿐 —
#   인프라(psycopg/sqlalchemy)나 어댑터를 전혀 끌어오지 않아 안쪽만 바라본다. 시그니처 반환형도 전부 도메인 모델.
#═══════════════════════════════════════════════════════
"""SensorRepository 포트 — tempio-server의 모든 영속화 계약을 한곳에 모은 저장소 인터페이스.

핵심 책임:
- 센서 리포트/시계열, 명령 로그, ACK 갱신 등 제어 파이프라인의 쓰기·조회 계약
- 대시보드(웹)·모바일 앱이 요구하는 매장/명령/센서/절감/제어 조회 계약
- 매장 스케줄·존별 온도·재실(last_occupied) 상태의 read/write 계약

주요 협력자(도메인 타입만 사용):
- app.core.ports.models.SensorReport (포트 경계 DTO)
- app.core.domain.models.* (Dashboard*/Mobile*/Comfort/Command/SensorReport 레코드)
- app.core.domain.models.schedule.StoreSchedule
구현체(Postgres 등 outbound 어댑터)가 이 ABC를 상속해 실제 SQL을 채운다.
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
    DashboardStoreDetail,
    DashboardStoreSummary,
    ComfortFeedback,
    MobileSettings,
    MobileTemperatureRange,
    MobileHomeSnapshot,
    MobileHomeZoneSnapshot,
    MobileRecentEventSource,
    SensorReportRecord,
    CommandLog,
)
from app.core.domain.models.schedule import StoreSchedule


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

    # 유일한 non-abstract 메서드: 기본 no-op 구현을 두어 관측용 부가기능을 옵셔널로 만든다.
    # 계약은 여전히 포트에 있되, 이 기록을 못/안 하는 어댑터도 ABC를 만족할 수 있게 한 것.
    def record_rule_device_command(
        self, cmd_id: int, aircon_id, node_id, hub_id, payload: dict
    ) -> None:
        """규칙 자동제어 명령을 device_commands에 기록(대시보드 명령뷰 가시성).

        기본 no-op — 관측용 best-effort. Postgres 구현체가 override.
        """
        return None

    @abstractmethod
    def get_command_logs(self, hub_id: str, limit: int = 50) -> list[CommandLog]: ...

    @abstractmethod
    def list_dashboard_store_summaries(self) -> list[DashboardStoreSummary]: ...

    @abstractmethod
    def create_store(self, name: str, store_type: str, address: str) -> str:
        """stores 테이블에 신규 매장 INSERT. 생성된 id(uuid str)를 반환한다."""
        ...

    @abstractmethod
    def get_dashboard_store_detail(self, store_id: str) -> Optional[DashboardStoreDetail]: ...

    @abstractmethod
    def list_dashboard_command_logs(
        self,
        store_id: str,
        limit: int = 50,
        cursor: str | None = None,  # 커서 기반 페이지네이션 — None이면 최신부터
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

    @abstractmethod
    def list_mobile_home_zone_snapshots(self, store_id: str) -> list[MobileHomeZoneSnapshot]:
        """TG-193: 매장 ACTIVE 에어컨별(zone) 최신 센서 스냅샷.
        페어링된 SENSOR_NODE(nodes.aircon_id) 기준 — 리딩 없는 에어컨도 포함(latest_* None).
        """
        ...

    # ── 스케줄 / 제어 상태 ────────────────────────────────────────────────

    @abstractmethod
    def get_store_schedule(self, store_id: str) -> Optional[StoreSchedule]:
        """stores.schedule JSONB를 StoreSchedule로 파싱하여 반환.
        매장이 없으면 None. 깨진 JSONB는 ValidationError를 잡아 StoreSchedule()로 강하 + 에러 로그.
        """
        ...

    @abstractmethod
    def save_store_schedule(
        self,
        store_id: str,
        schedule: StoreSchedule,
    ) -> Optional[StoreSchedule]:
        """stores.schedule을 전체 교체(PUT semantics). 매장 없으면 None."""
        ...

    @abstractmethod
    def get_store_zone_temperatures(
        self,
        store_id: str,
    ) -> list[dict[str, Any]]:
        """매장 에어컨별 최신 온도 반환. 항목: {"name": str, "temp": float}.
        센서 리딩이 없는 에어컨은 목록에서 제외.
        """
        ...

    @abstractmethod
    def get_last_occupied(self, store_id: str) -> bool | None:
        """stores.last_occupied 반환. NULL(첫 배포·truncate 직후)이면 None."""
        ...

    @abstractmethod
    def save_last_occupied(self, store_id: str, occupied: bool) -> None:
        """stores.last_occupied를 갱신. 매장이 없으면 무시."""
        ...
