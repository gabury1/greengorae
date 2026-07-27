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
    ) -> None:
        """MQTT ACK 수신 결과로 device_commands 행 하나의 상태를 ACKED/FAILED로 갱신한다.

        hub_id(mac)+cmd_id+status IN (PENDING, SENT)와 매치되는 행이 없으면(이미
        처리됐거나 애초에 없는 cmd_id) 조용히 0행 갱신으로 끝난다 — 예외 없음.
        """
        ...

    def list_dashboard_command_logs(
        self,
        store_id: str,
        limit: int = 50,
        cursor: str | None = None,  # 커서 기반 페이지네이션 — None이면 최신부터
    ) -> list[CommandLogView]:
        """매장의 명령 로그를 최신순 커서 페이지네이션으로 조회한다.

        Raises:
            AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND): store_id에
                해당하는 매장이 없으면.
        """
        ...

    def get_dashboard_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> Optional[ManualControlTargetView]:
        """수동 제어 명령을 보낼 수 있는 대상(허브·IR 노드 MAC)을 조회한다.

        Returns:
            aircon_id가 store_id 소속의 ACTIVE 에어컨이고, ONLINE/PROVISIONING
            상태의 IR 노드·허브가 매핑돼 있으면 그 대상. 조건을 만족하는 대상이
            없으면(에어컨 부재, 비활성, IR 노드 미배정, 허브·노드 오프라인 등)
            예외 없이 None.
        """
        ...

    def create_dashboard_manual_control_records(
        self,
        store_id: str,
        aircon_id: str,
        member_id: str,
        payload: dict,
    ) -> ManualControlRecordsView:
        """수동 제어 요청·명령 레코드를 한 트랜잭션으로 생성한다.

        Raises:
            AppException(DashboardErrorCode.DASHBOARD_AIRCON_NOT_FOUND):
                get_dashboard_manual_control_target 기준으로 제어 가능 대상이 없으면.
                호출측(ManualControlUsecase)이 이미 같은 조회로 존재를 확인한 뒤이므로,
                여기서 다시 없다면 그 확인과 이 호출 사이의 TOCTOU(대상이 방금
                오프라인/삭제)다.
        """
        ...

    def mark_dashboard_device_command_failed(
        self,
        command_id: str,
        error_message: str,
    ) -> None:
        """command_id의 device_commands 행을 FAILED로 마킹한다.

        command_id에 해당하는 행이 없으면 조용히 0행 갱신으로 끝난다 — 예외 없음.
        """
        ...

    def mark_dashboard_device_command_sent(
        self,
        command_id: str,
        mqtt_cmd_id: int,
    ) -> None:
        """command_id의 device_commands 행을 SENT로 마킹하고 payload에 mqtt_cmd_id를 얹는다.

        command_id에 해당하는 행이 없으면 조용히 0행 갱신으로 끝난다 — 예외 없음.
        """
        ...
