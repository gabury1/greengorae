"""DeviceCommandRepository 포트 — 기기 명령(device_commands) 발행·조회·수동 제어 계약. 정본.

목적: 대시보드 수동 제어(명령 레코드 생성→SENT/FAILED 마킹)와 ACK 상태 갱신·
      명령 로그 조회를 God 저장소(SensorRepository)에서 떼어내, device_commands가 자기
      계약으로 소유하는 독립 driven 포트로 둔다. 여러 엔티티를 조인한 투영(수동 제어
      대상 조회)은 여기 두지 않는다 —
      ports.queries.device_command_queries.DeviceCommandQueries 소관.
주요 협력자:
  · 구현체 PostgresDeviceCommandRepository (outbound 어댑터).
  · ports.queries.device_command_queries (DeviceCommandQueries) — 조회 계약. 구현이
    PostgresDeviceCommandQueries 로 파일이 갈려 있다(독립성 계약이 파일 단위라 두 구현은
    서로 import 하지 않는다).
  · CommandService — MQTT ACK 수신 시 device_commands 상태 갱신(runtime.command_logs 쪽
    발급·정착(`issue`/`settle`)은 TelemetryRepository 소관 — 별도 계약, 다른 테이블).
  · ManualControlUsecase — 레코드 생성 → 발행 → SENT/FAILED 마킹의 흐름.
  · GetCommandsLogsUsecase — 대시보드 명령 로그 커서 페이지네이션 조회.
"""

from typing import Protocol

from app.core.domain.models.device.device_command import DeviceCommand
from app.core.ports.contracts.dashboard import (
    CommandLogView,
    ManualControlRecordsView,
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

    def list_command_logs(
        self,
        store_id: str,
        limit: int = 50,
        cursor: str | None = None,  # 커서 기반 페이지네이션 — None이면 최신부터
    ) -> list[CommandLogView]:
        """매장의 명령 로그를 최신순 커서 페이지네이션으로 조회한다.

        Raises:
            AppException(StoreErrorCode.DASHBOARD_STORE_NOT_FOUND): store_id에
                해당하는 매장이 없으면.
        """
        ...

    def issue_manual_control(
        self,
        store_id: str,
        command: DeviceCommand,
    ) -> ManualControlRecordsView:
        """수동 제어 명령 레코드를 한 트랜잭션으로 생성한다.

        **입력은 엔티티다.** 전에는 `(store_id, aircon_id, member_id, payload)` 스칼라
        넷을 받아 어댑터가 `id`·`command_type`·`source`·`status` 를 직접 박았고,
        `DeviceCommand.issue` 의 프로덕션 호출부가 0이었다 — 저장 제약
        (`ck_device_commands_ir_target`·`…_node_target`·`…_hub_target` 의 타겟 필수와
        `ck_device_commands_manual_source` 의 `MANUAL` 지시자 필수)을 엔티티가 저장 전에
        거는 판정이 아무도 안 부르는 코드에 들어 있었다는 뜻이다. 지금은 **운영 경로**가
        그 팩토리를 탄다.

        ⚠️ **"유일한 생성 경로"는 아니다.** `dev_seed.py` 가 `DeviceCommandRow` 를 엔티티
        없이 직접 INSERT 하며 `command_type`·`source`·`status` 를 raw 문자열로 박는다
        (dev 전용 · `container` 가 `ensure_dev_membership_context` 를 무조건 배선하고 그
        함수가 `ensure_dev_mobile_test_data` 를 부르므로, `enable_dev_auth_token` 을 켠
        환경에서는 도달한다). 어휘를 개명하면 그쪽도 함께 고쳐야 한다.
        생성 경로를 셀 때는 `grep -rn "DeviceCommandRow" app/` 로 재라 — 이 문장이 아니라
        그 명령이 정본이다.

        **이 슬롯은 전에 `create_dashboard_manual_control_records` 였다**(2026-08-01 개명).
        세 낱말이 다 거짓이었다: `dashboard` 는 **인바운드 채널 이름**이라 포트가 알면 안
        되고(모바일·MQTT 가 같은 저장소를 부르는 순간 이름이 거짓이 된다), `device_command`
        는 `DeviceCommandRepository` 안이라 중복이며, `records`(복수)는 요청·명령 두 테이블을
        함께 쓰던 때의 흔적인데 `dashboard_ac_control_requests` 는 20260727_0002 에서
        걷혔다 — 오늘은 한 행이다. `create` 가 아니라 `issue` 인 이유: 이 자리는 정본 CRUD 가
        아니라 **원자**다(TOCTOU 재조회 + INSERT). 이 레포의 원자 이름은 동사가 앞에 오고
        (`announce`·`release`·`claim_slot`·`unpair`·`decommission`·`close`), 엔티티 팩토리가
        `DeviceCommand.issue` 라 같은 동사를 쓰면 "엔티티가 발행한 것을 저장소가 발행한다"가
        한 낱말로 읽힌다.

        ⚠️ **엔티티가 들고 와도 저장소가 그 값을 쓰지 않는 필드가 있다** — 이유는 어댑터의
        `.values()` 옆에 각각 적혀 있다:
          · `expires_at` — DB 시계 기준 TTL(clock 규약 §6). 어댑터가 `now() + TTL` 로 찍는다.
          · `created_at` — `server_default now()`(DB 시계)를 받는다.
          · `node_id`·`hub_id` — INSERT 직전 재조회한 대상이 정본이다(아래 Raises).
        나머지 Optional(`decision_id`·`sent_at`·`acked_at`·`error_message`)도 `.values()`
        에 없다. `issue` 가 방금 세운 명령에서는 그 넷이 `None` 이라 지금은 차이가 없지만,
        **이미 전이된 명령을 이 슬롯에 넘기면 그 값들이 조용히 버려진다** — 전이를 저장하는
        것은 `mark_*` 슬롯의 몫이다. 어느 컬럼이 실리는지는 어댑터의 `.values()` 가 정본이다.

        Returns:
            발급된 `control_request_id` 와 저장된 명령 id. **엔티티가 아니다** —
            `control_request_id` 는 어느 테이블에도 없이 발급만 되므로(어댑터 주석 참조)
            `DeviceCommand` 가 실어 나를 수 없고, 두 값 모두 그대로 응답 본문
            (`dto.dashboard_response.ManualControlResponse`)으로 나간다. 쓰기 슬롯이
            엔티티를 반환한다는 규칙의 예외로, 반환형 교체는 응답 계약 변경(FE 동시 수정)이
            딸려 있어 별건이다.
        Raises:
            AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND):
                get_dashboard_manual_control_target 기준으로 제어 가능 대상이 없으면.
                호출측(ManualControlUsecase)이 이미 같은 조회로 존재를 확인한 뒤이므로,
                여기서 다시 없다면 그 확인과 이 호출 사이의 TOCTOU(대상이 방금
                오프라인/삭제)다.
        """
        ...

    def mark_failed(
        self,
        command_id: str,
        error_message: str,
    ) -> None:
        """command_id의 device_commands 행을 FAILED로 마킹한다.

        command_id에 해당하는 행이 없으면 조용히 0행 갱신으로 끝난다 — 예외 없음.
        """
        ...

    def mark_sent(
        self,
        command_id: str,
        mqtt_cmd_id: int,
    ) -> None:
        """command_id의 device_commands 행을 SENT로 마킹하고 payload에 mqtt_cmd_id를 얹는다.

        command_id에 해당하는 행이 없으면 조용히 0행 갱신으로 끝난다 — 예외 없음.
        """
        ...
