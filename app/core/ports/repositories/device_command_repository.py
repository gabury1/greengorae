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

from datetime import datetime
from typing import Callable, Optional, Protocol
from uuid import UUID

from app.core.ports.repositories.store_scope import UNSET, Unset
from app.core.domain.models.device.device_command import DeviceCommand


class DeviceCommandRepository(Protocol):
    """device_commands 갱신·조회 + 수동 제어 기록 생성 계약."""

    def find_latest(self, *, hub_mac: str, mqtt_cmd_id: int) -> Optional[DeviceCommand]:
        """허브 MAC 과 브로커 발행 번호로 살아 있는 명령 하나를 되찾는다. 없으면 `None`.

        ACK 는 우리 uuid 를 모르고 브로커가 매긴 `mqtt_cmd_id` 만 들고 온다. 그 값은
        `payload` JSONB 안의 키 하나로 들어가 있어(`DeviceCommand.mark_sent` 가 넣는다)
        이 조회는 JSON 을 뒤진다 — 전용 컬럼으로 빼면 인덱스가 붙지만 마이그레이션이
        딸린 별건이다.

        ⚠️ **이름이 `find_by` 가 아닌 이유.** 이 레포에서 `find_by` 는 **UNIQUE 제약이
        단건을 보장하는 자연키** 조회다(래칫 `test_find_by_slot_keys_match_a_full_unique_constraint`
        가 그 짝을 강제한다). (허브, 발행번호) 에는 그런 제약이 없다 — 그래서 `find_latest` 다.

        ⚠️ **(허브, 발행번호) 는 진짜 유일키가 아니다.** `mqtt_cmd_id` 는 1~65535 순환이라
        한 바퀴 돌면 같은 번호가 재사용되고, 옛 명령 행이 그대로 남아 있다. 그래서 이
        슬롯은 **가장 최근 것 하나**를 준다 — 살아 있는 명령은 언제나 그중 제일 나중 것이다.
        구 `update_device_command_ack` 은 대신 `status IN ('PENDING','SENT')` 술어로 그
        유일성을 만들었는데, 그 술어는 사실 **도메인 규칙**(끝난 명령은 다시 못 바꾼다)이라
        SQL 이 지고 있으면 안 됐다. 지금 그 판정은 `DeviceCommand.mark_acked`/`fail` 이 진다.
        """
        ...

    def find_all(
        self,
        *,
        store_id: str,
        limit: int = 50,
        after: tuple[datetime, str] | Unset = UNSET,
    ) -> list[DeviceCommand]:
        """매장의 명령을 최신순으로 준다. **저장값 그대로다.**

        ⚠️ **`after` 는 정렬 키 한 지점이다**(`(created_at, id)`). 그 지점보다 **과거**인
        행만 준다 — 정렬이 `created_at DESC, id DESC` 라 튜플 `<` 가 그 방향이다.
        `offset` 이 아니라 keyset 인 이유: 그 사이 새 명령이 들어와도 지점이 안 움직여
        페이지 경계에서 행이 겹치거나 빠지지 않는다. 클라이언트는 이 지점을 불투명 토큰으로
        받아 되돌려준다(`common/pagination.CursorCodec`).

        ⚠️ **정렬 튜플의 순서가 계약이다.** keyset 비교가 같은 순서를 쓰므로 한쪽만 바꾸면
        페이지가 조용히 어긋난다. `id` 가 타이브레이커라 같은 시각의 행도 유일하게 갈린다.

        구 이름은 `list_command_logs` 였고 `CommandLogView`(조회 투영)를 돌려줬다.
        정본 포트가 View 를 돌려주면 "표시 판정을 태운 값"과 "저장값"이 같은 계약으로
        섞인다 — 그 View 는 `status` 를 `case(… expires_at < now() → 'EXPIRED')` 로
        **SQL 에서 판정해** 담았는데, 그건 `DeviceCommand.effective_status` 가 지는
        도메인 규칙이고 경계도 갈려 있었다(여기 `<=`, 그쪽 `<`).

        지금은 저장값만 준다. 만료 표시가 필요한 호출자는 엔티티에게 묻는다:
        `command.effective_status(now)` — `Hub`/`Node` 가 `effective_status` 를 쓰는 것과
        같은 모양이다("물어보되 담지 않는다").

        ⚠️ **매장 경계는 조인으로 진다.** `device_commands` 에 `store_id` 컬럼이 없어서
        에어컨·(노드→에어컨)·허브 셋 중 하나로 매장에 닿는다. 그래서 이 슬롯의 `store_id`
        는 다른 정본 포트처럼 한 컬럼 술어가 아니다.

        ⚠️ **`cursor` 는 아직 아무것도 안 한다.** 시그니처에만 있고 본문이 안 쓴다 —
        구 슬롯부터 그랬다. 실제 페이지네이션은 `limit` 뿐이다.

        Raises:
            AppException(StoreErrorCode.STORE_NOT_FOUND): store_id에
                해당하는 매장이 없으면.
        """
        ...

    def create(self, command: DeviceCommand) -> DeviceCommand:
        """명령 한 행을 만든다. **입력도 반환도 엔티티다.**

        **이 슬롯은 이름이 두 번 바뀌었다.** `create_dashboard_manual_control_records`
        → `issue_manual_control`(2026-08-01) → `create`(2026-08-02). 마지막 판이 걷은 것:
          · `manual_control` — 인바운드 채널 이름이다. 포트는 "무엇을 하는가"를 말하지
            "누가 부르는가"를 말하지 않는다.
          · `store_id` 인자 — `device_commands` 에 그 컬럼이 없다. 저장에 안 쓰이고 어댑터의
            재조회 인자였을 뿐이다.
          · `issue` 라는 원자 동사 — 실제로 원자가 아니었다. 조회와 INSERT 가 **다른
            세션**이라(구 어댑터 주석이 그렇게 적어 뒀다) TOCTOU 를 닫지 못했다.
            지금은 한 문장이라 정본 C 다.

        ⚠️ **엔티티가 들고 와도 저장소가 안 쓰는 컬럼이 둘 있다** — 둘 다 DB 시계다
        (clock 규약 §6). `expires_at` 은 어댑터가 `now() + TTL` 로, `created_at` 은
        `server_default now()` 로 정한다. 그래서 이 슬롯은 **입력 엔티티가 아니라
        저장된 행으로 재구성해** 돌려준다.

        ⚠️ **이 슬롯이 `device_commands` 로 가는 유일한 길은 아니다.** `dev_seed.py` 가
        엔티티를 안 거치고 직접 INSERT 하며 `command_type`·`source`·`status` 를 raw 문자열로
        박는다(dev 전용이지만 `container` 가 무조건 배선한다). 어휘를 개명하면 그쪽도 함께
        고쳐야 한다. 세는 명령: `grep -rn "DeviceCommandRow" app/`

        Returns:
            저장된 행으로 재구성한 엔티티(정본 C 의 "RETURNING 행으로 재구성").
        Raises:
            AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND): 타겟
                (에어컨/노드/허브)이 없어 FK 가 걸리면. 호출자는 그 앞에서 이미 같은
                코드로 존재를 확인한다 — 여기 걸리는 것은 그 확인과 이 쓰기 사이에
                대상이 사라진 경우다.
        """
        ...

    def update(self, command_id: UUID, mutate: Callable[[DeviceCommand], None]) -> DeviceCommand:
        """정본 U — 비관적 락 5단계. 무엇이 옳은지는 엔티티가 판정한다.

        구 `mark_failed(command_id, error_message)` 를 이 슬롯이 받는다. 그 슬롯은
        `WHERE id` 하나로 `.values(status="FAILED", …)` 를 발행해 **엔티티가 지는 종착 방어를
        아예 안 걸었다** — 이미 `ACKED` 인 명령도 `FAILED` 로 되돌렸고, 저장 제약
        `ck_device_commands_acked_at` 은 `status != 'ACKED'` 면 무조건 통과라 `acked_at` 이
        남은 `FAILED` 행이 DB 오류 없이 만들어졌다. 도달 경로는 형제 슬롯
        `update_device_command_ack` 이 주석으로 적어 둔 그 경쟁의 반대 방향이다(발행 →
        publish → 마킹 사이에 ACK 가 먼저 도착).

        이제 그 판정은 `DeviceCommand.fail` / `mark_sent` / `mark_acked` 가 진다 — 갈 수 없는
        전이는 `COMMAND_TRANSITION_FORBIDDEN` 으로 거절된다.

        ⚠️ **`command_id` 가 `UUID` 다.** 구 슬롯은 `str` 을 받았는데 정본 U 규약이 식별자를
        엔티티 타입으로 받는다. 호출부(`ManualControlUsecase`)가 쥔
        호출부는 이제 `issue_manual_control` 이 돌려준 엔티티의 `id`(UUID)를 그대로 넘긴다 —
        전에는 그 자리에 조회 투영의 `command_id`(문자열)가 있어 변환이 필요했다.

        Args:
            command_id: 대상 명령.
            mutate: 잠근 행에서 복원한 엔티티를 고치는 콜백. 엔티티 메서드를 부른다.
        Returns:
            갱신된 행으로 재구성한 엔티티. 저장값 그대로다.
        Raises:
            AppException: 대상이 없으면 DeviceErrorCode.COMMAND_NOT_FOUND.
                갈 수 없는 전이면 콜백이 던진 것을 그대로 올린다
                (DeviceErrorCode.COMMAND_TRANSITION_FORBIDDEN).
        """
        ...
