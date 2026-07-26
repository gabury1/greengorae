"""DeviceCommandRepository 포트 — 기기 명령(device_commands) 발행·조회·수동 제어 계약.

목적: 대시보드 수동 제어(대상 조회→명령 레코드 생성→SENT/FAILED 마킹)와 ACK 상태 갱신·
      명령 로그 조회를 God 저장소(SensorRepository)에서 떼어내, device_commands가 자기
      계약으로 소유하는 독립 driven 포트로 둔다.
주요 협력자:
  · 구현체 PostgresDeviceCommandRepository (outbound 어댑터).
  · CommandService — MQTT ACK 수신 시 device_commands 상태 갱신(save_command_log 등
    나머지는 TelemetryRepository 소관 — 별도 계약, 다른 테이블).
  · ManualControlUsecase — 대상 조회 → 레코드 생성 → 발행 → SENT/FAILED 마킹의 흐름.
  · GetCommandsLogsUsecase — 대시보드 명령 로그 커서 페이지네이션 조회.
"""

from typing import Optional, Protocol

from app.core.ports.contracts.dashboard import (
    CommandLogView,
    ManualControlRecordsView,
    ManualControlTargetView,
)


class DeviceCommandRepository(Protocol):
    """device_commands 갱신·조회 + 수동 제어 기록 생성 계약."""

    def update_device_command_ack(
        self,
        hub_id: str,
        cmd_id: int,
        success: bool,
    ) -> None: ...

    def list_dashboard_command_logs(
        self,
        store_id: str,
        limit: int = 50,
        cursor: str | None = None,  # 커서 기반 페이지네이션 — None이면 최신부터
    ) -> list[CommandLogView]: ...

    def get_dashboard_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> Optional[ManualControlTargetView]: ...

    def create_dashboard_manual_control_records(
        self,
        store_id: str,
        aircon_id: str,
        member_id: str,
        payload: dict,
    ) -> ManualControlRecordsView: ...

    def mark_dashboard_device_command_failed(
        self,
        command_id: str,
        error_message: str,
    ) -> None: ...

    def mark_dashboard_device_command_sent(
        self,
        command_id: str,
        mqtt_cmd_id: int,
    ) -> None: ...
