"""ports · Repository — 기기 명령(device_commands) 발행·조회·수동 제어 계약. 정본."""

from dataclasses import dataclass
from datetime import datetime
from typing import Callable, Optional, Protocol, Sequence
from uuid import UUID

from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_type import CommandType


@dataclass(frozen=True)
class SettledCommand:
    """끝났지만 아직 DB 로 내려가지 않은 명령과, 내려간 뒤 지울 때 내미는 영수증."""

    command: DeviceCommand
    receipt: str


class DeviceCommandRepository(Protocol):
    def find(self, command_id: UUID, *, for_update: bool = False) -> Optional[DeviceCommand]:
        """명령 id 로 행 하나를 찾는다. 없으면 `None`. 저장값 그대로다.

        제어 워커가 큐에서 받은 작업의 `command_id` 로 보낼 명령을 읽는 슬롯이다. 매장 경계
        조건은 없다 — `update` 와 같은 까닭으로, 경계는 기록할 때 호출부가 이미 쳤다.

        `for_update` 의 뜻은 `find_latest` 와 같다.
        """
        ...

    def find_many(self, command_ids: Sequence[UUID]) -> list[DeviceCommand]:
        """명령 id 묶음으로 행들을 한 번에 찾는다. 없는 id 는 빠지고, 순서는 약속하지 않는다. 저장값 그대로다.

        제어 워커가 자동 명령 묶음(버킷 하나에 수백 건)을 조회 한 번으로 읽는 슬롯이다. 잠그지 않는다.
        """
        ...

    def mark_sent_many(self, command_ids: Sequence[UUID], *, now: datetime) -> int:
        """묶음 중 아직 PENDING 인 행을 한 문장으로 SENT 로 적는다. 바꾼 행 수를 준다.

        NOTE **상태 판정을 엔티티가 아니라 SQL 술어(`status = 'PENDING'`)가 지는 유일한 슬롯이다.**
        자동 묶음은 버킷 하나에 수백 건이라, 명령마다 잠그고 `update(mutate)` 로 고치면 왕복이 그만큼
        든다. 전이 규칙은 `DeviceCommand.mark_sent` 와 같다 — PENDING 만 SENT 가 되고 `sent_at` 에
        `now` 를 찍는다. 그 사이 ACK 가 먼저 와 ACKED 가 된 행은 술어에 걸리지 않아 그대로 남는다.
        """
        ...

    def has_newer(self, command: DeviceCommand) -> bool:
        """같은 대상 · 같은 종류에 이 명령보다 나중에 만든 명령이 있나.

        제어 큐는 순서를 지키지 않는다. 22도 → 23도를 연달아 누르면 22도가 나중에 올 수 있다.
        보내기 직전에 이것을 물어 늦게 온 옛 명령을 거른다. 「나중」은 정렬 키
        `(created_at, id)` 로 잰다 — 같은 시각이면 uuid7 인 `id` 가 가른다. 대상은 종류가
        정한 칸(`DeviceCommand.TARGET_BY_TYPE`)이다. 더 새 명령의 상태는 보지 않는다.
        """
        ...

    def find_open(self, *, hub_id: UUID, command_type: CommandType) -> list[DeviceCommand]:
        """한 허브 · 한 종류의 아직 안 끝난 명령(저장값 PENDING · SENT)을 준다. 순서는 약속하지 않는다.

        화이트리스트에는 ACK 가 없어, 허브가 상태 보고에 실은 확정 revision 으로 그 허브의
        `SET_WHITELIST` 행을 끝낼 때 읽는다. 끝낼지는 엔티티 전이가 정하고, 여기서는 고르기만 한다.
        잠그지 않는다 — 고칠 때 `update` 가 행마다 다시 잠그고 판정한다.
        """
        ...

    def find_latest(self, *, hub_mac: str, cmd_id: int, for_update: bool = False) -> Optional[DeviceCommand]:
        """허브 MAC 과 명령 번호(`cmd_id` 칸)로 살아 있는 명령 하나를 되찾는다. 없으면 `None`.

        ACK 는 우리 uuid 를 모르고 브로커가 매긴 `mqtt_cmd_id` 만 들고 온다. 그 값은
        `payload` JSONB 안의 키 하나로 들어가 있어(`DeviceCommand.mark_sent` 가 넣는다)
        이 조회는 JSON 을 뒤진다 — 전용 컬럼으로 빼면 인덱스가 붙지만 마이그레이션이
        딸린 별건이다.

        NOTE **이름이 `find_by` 가 아닌 이유.** 이 레포에서 `find_by` 는 **UNIQUE 제약이
        단건을 보장하는 자연키** 조회다(래칫 `test_find_by_slot_keys_match_a_full_unique_constraint`
        가 그 짝을 강제한다). (허브, 발행번호) 에는 그런 제약이 없다 — 그래서 `find_latest` 다.

        NOTE **(허브, 발행번호) 는 진짜 유일키가 아니다.** `mqtt_cmd_id` 는 1~65535 순환이라
        한 바퀴 돌면 같은 번호가 재사용되고, 옛 명령 행이 그대로 남아 있다. 그래서 이
        슬롯은 **가장 최근 것 하나**를 준다 — 살아 있는 명령은 언제나 그중 제일 나중 것이다.
        **"끝난 명령은 다시 못 바꾼다"를 여기 술어로 만들지 않는다.** 그것은 도메인 규칙이라
        `DeviceCommand.mark_acked`/`fail` 이 진다 — SQL 술어로 만들면 판정이 두 곳으로 갈리고,
        걸러진 행은 예외 없이 0행으로 나가 아무도 못 본다.

        `for_update` — 세 축은 `StoreRepository.find` 와 같다:
          · **`True` 는 "고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧 그 행을
            고칠 자리라면 켠다. 끄고 읽으면 두 문장 사이에 남이 그 행을 바꿀 수 있다.
          · **`UnitOfWork` 안에서만 뜻이 있다.** 밖에서 켜면 읽기 세션이 그 자리에서
            끝나며 락이 풀려, 잠근 적 없는 것과 같아진다. 경계를 여는 것은 호출부다.
          · **켜면 안 고칠 행도 커밋까지 잠근다.** 판정이 거짓으로 나 쓰기를 안 해도 락은
            남는다 — 읽고 끝낼 자리에는 켜지 마라.

        NOTE **기본값이 `False` 이고, 이것으로 닫힌다고 주장하지 않는다.** 이 슬롯이
        `None` 을 주는 갈래(그 짝의 행이 아직·이미 없다)는 어떤 락으로도 안 닫힌다 —
        **0행을 매치한 `SELECT … FOR UPDATE` 는 아무것도 잠그지 않는다**(2026-08-06 실 DB
        반증: A 가 없는 키를 `FOR UPDATE` 로 잡아도 B 의 같은 키 INSERT 가 0.00s 로 통과,
        대조군은 5초 대기). 행이 있는 갈래에서 켤 값어치는 호출부가 판단한다.
        """
        ...

    def create(self, command: DeviceCommand) -> DeviceCommand:
        """명령 한 행을 만든다. **입력도 반환도 엔티티다.**

        **채널 이름도 매장 인자도 받지 않는다.** 포트는 "무엇을 하는가"를 말하지 "누가
        부르는가"를 말하지 않는다 — 수동 제어는 이 슬롯을 타는 인바운드 채널 하나일 뿐이다.
        `store_id` 도 없다: `device_commands` 에 그 컬럼이 없어 저장에 쓸 자리가 없고,
        매장 경계는 발행 전에 호출부가 친다.

        **INSERT 한 문장이다.** 대상 존재를 앞에서 다시 읽지 않는다 — 그 재조회는 별도
        세션이라 TOCTOU 를 못 닫고, 실제로 잘못된 쓰기를 막는 것은 FK 제약이다(아래 Raises).

        NOTE **엔티티가 들고 와도 저장소가 안 쓰는 컬럼이 둘 있다** — 둘 다 DB 시계다
        (clock 규약 §6). `expires_at` 은 어댑터가 `now() + TTL` 로, `created_at` 은
        `server_default now()` 로 정한다. 그래서 이 슬롯은 **입력 엔티티가 아니라
        저장된 행으로 재구성해** 돌려준다.

        NOTE **이 슬롯이 `device_commands` 로 가는 유일한 길은 아니다.** `dev_seed.py` 가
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

    def create_many(self, commands: Sequence[DeviceCommand]) -> list[DeviceCommand]:
        """명령 여러 행을 한 문장으로 만든다. 칸은 `create` 와 같다.

        버킷 계산이 한 묶음의 자동 명령을 한 번에 넣는 슬롯이다. 한 행이라도 대상이 없으면
        묶음 전체가 들어가지 않는다 — 한 행씩 다시 넣을지는 호출부가 정한다.

        Returns:
            저장된 행으로 재구성한 엔티티. 차례는 약속하지 않는다 — id 로 맞춘다.
        Raises:
            AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND): 대상이 없는 행이 섞이면.
        """
        ...

    def find_scheduled_since(self, *, aircon_ids: Sequence[UUID], tick_at: datetime) -> list[DeviceCommand]:
        """그 에어컨들의 자동 틱 명령 중 `tick_at` 이 주어진 경계와 같거나 나중인 것. 저장값 그대로다.

        버킷 계산이 넣기 전에 묻는다. 같은 틱의 명령이 이미 있으면 같은 버킷이 두 번 온 것이고,
        더 새 틱의 명령이 있으면 늦게 온 옛 버킷이다. 둘 다 새로 넣지 않는다. 자동 틱이 아닌
        명령(`tick_at` 이 빈 행)은 담지 않는다.
        """
        ...

    def find_unsent(self, *, created_after: datetime, created_before: datetime) -> list[DeviceCommand]:
        """`created_after` 부터 `created_before` 앞까지 기록된 PENDING 명령 중 자동이 아닌 것. 저장값 그대로다.

        와치독이 기록만 되고 안 나간 명령을 다시 넣으려고 묻는다. 자동 명령(`source=AUTO`)은 담지
        않는다 — 그 PENDING 은 묶음 메시지가 다시 와서 보낸다. 만료는 거르지 않는다(엔티티의
        `is_expired` 가 판정한다). 순서는 약속하지 않는다.
        """
        ...

    def update(self, command_id: UUID, mutate: Callable[[DeviceCommand], None]) -> DeviceCommand:
        """정본 U — 비관적 락 5단계. 무엇이 옳은지는 엔티티가 판정한다.

        **상태 전이의 종착 방어는 엔티티가 진다** — `DeviceCommand.fail` / `mark_sent` /
        `mark_acked` 가 갈 수 없는 전이를 `COMMAND_TRANSITION_FORBIDDEN` 으로 거절한다.
        이 슬롯은 그 판정을 SET 절로 대신하지 않는다: 콜백이 거절하면 UPDATE 자체가
        발행되지 않는다.

        NOTE **DB 는 그 방어를 대신 걸어주지 않는다.** 저장 제약
        `ck_device_commands_acked_at` 은 `status != 'ACKED'` 면 무조건 통과라, `acked_at` 이
        남은 `FAILED` 행도 DB 오류 없이 만들어진다. 그 경쟁이 실제로 오는 방향은 발행 →
        publish → 마킹 사이에 ACK 가 먼저 도착하는 자리다.

        NOTE **`command_id` 가 `UUID` 다** — 정본 U 규약이 식별자를 엔티티 타입으로 받는다.
        호출부는 `create` 가 돌려준 엔티티의 `id` 를 그대로 넘긴다. 문자열을 받으면 조회
        투영의 식별자를 그대로 꽂을 수 있게 되어 타입이 경계를 못 지킨다.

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

    def read_settled(self, *, limit: int) -> list[SettledCommand]:
        """끝났지만 아직 DB 로 내려가지 않은 명령을 최대 `limit` 개 줍는다. 꺼낸다고 지워지지 않는다.

        같은 명령은 몇 번을 끝내려 해도 한 번만 나온다. 순서는 약속하지 않는다.
        """
        ...

    def forget_settled(self, receipts: Sequence[str]) -> None:
        """DB 에 넣은 것을 확인한 항목을 영수증으로 지운다. 없는 항목은 조용히 넘어간다."""
        ...

    def find_overdue(self, *, expired_before: datetime, limit: int) -> list[DeviceCommand]:
        """아직 안 끝난 명령 중 `expires_at` 이 `expired_before` 보다 앞인 것을 최대 `limit` 개 줍는다.

        만료를 적을지는 엔티티 전이(`expire`)가 정한다. 여기서는 고르기만 한다. 순서는 약속하지 않는다.
        """
        ...
