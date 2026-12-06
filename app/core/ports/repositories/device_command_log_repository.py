"""ports · Repository — 끝난 기기 명령이 쌓이는 DB 쪽 계약(명령 로그 조회 · 번호 시드 · 끝난 명령 넣기)."""

from datetime import datetime
from typing import Protocol, Sequence
from uuid import UUID

from app.core.domain.models.device.device_command import DeviceCommand
from app.core.ports.repositories.store_scope import UNSET, AnyStore, Unset


class DeviceCommandLogRepository(Protocol):
    def find_all(
        self,
        *,
        store_id: str | AnyStore,
        hub_id: UUID | Unset = UNSET,
        limit: int = 50,
        after: tuple[datetime, str] | Unset = UNSET,
    ) -> list[DeviceCommand]:
        """매장의 명령을 최신순으로 준다. **저장값 그대로다.**

        `store_id=ANY_STORE` 면 매장 경계 없이 고른다(플랫폼 관리자의 허브 명령 로그). 그때는
        에어컨이 없는 설정 명령도 담긴다. `hub_id` 를 주면 그 허브의 명령만 고른다.

        NOTE **`after` 는 정렬 키 한 지점이다**(`(created_at, id)`). 그 지점보다 **과거**인
        행만 준다 — 정렬이 `created_at DESC, id DESC` 라 튜플 `<` 가 그 방향이다.
        `offset` 이 아니라 keyset 인 이유: 그 사이 새 명령이 들어와도 지점이 안 움직여
        페이지 경계에서 행이 겹치거나 빠지지 않는다. 클라이언트는 이 지점을 불투명 토큰으로
        받아 되돌려준다(`common/pagination.CursorCodec`).

        NOTE **정렬 튜플의 순서가 계약이다.** keyset 비교가 같은 순서를 쓰므로 한쪽만 바꾸면
        페이지가 조용히 어긋난다. `id` 가 타이브레이커라 같은 시각의 행도 유일하게 갈린다.

        NOTE **표시 상태를 담지 않는다.** 이 슬롯은 `status` 를 저장값 그대로 준다.
        만료 표시가 필요한 호출자는 엔티티에게 묻는다: `command.effective_status(now)` —
        `Hub`/`Node` 가 `effective_status` 를 쓰는 것과 같은 모양이다("물어보되 담지 않는다").
        여기서 `case(… expires_at < now() → 'EXPIRED')` 로 판정해 담으면 만료 경계가
        엔티티와 SQL 두 곳에 생기고, 둘이 갈려도 조회 결과만 봐서는 안 보인다.

        NOTE **매장 경계는 조인으로 진다.** `device_commands` 에 `store_id` 컬럼이 없어서
        에어컨·(노드→에어컨)·허브 셋 중 하나로 매장에 닿는다. 그래서 이 슬롯의 `store_id`
        는 다른 정본 포트처럼 한 컬럼 술어가 아니다.

        NOTE **잠그지 않는다 — `for_update` 를 받지 않는다.** 목록 조회라 잠글 대상이
        "이 행"이 아니라 페이지 한 장이고, 다음 페이지는 다른 행 집합이라 락이 무엇을
        보장하는지 말할 수 없다. 고칠 행이 정해진 자리는 `find_latest` 다.

        Raises:
            AppException(StoreErrorCode.STORE_NOT_FOUND): store_id에
                해당하는 매장이 없으면.
        """
        ...

    def latest_cmd_ids(self, hub_macs: Sequence[str]) -> dict[str, int]:
        """허브마다 가장 최근 행의 명령 번호를 준다. 번호가 없거나 행이 없는 허브는 빠진다.

        캐시 카운터를 잃었을 때 시드를 정하는 조회라, 키가 없을 때만 돈다. 번호는 1~65535 를
        돌아 MAX 가 아니라 가장 최근 것이다.
        """
        ...

    def add_settled_many(self, commands: Sequence[DeviceCommand]) -> int:
        """끝난 명령을 엔티티가 들고 온 값 그대로 넣고, 새로 들어간 행 수를 준다.

        `created_at` · `expires_at` 을 포함해 시각을 DB 시계로 다시 찍지 않는다 — 진행 중 저장소에서
        끝난 기록이 그대로 내려와야 한다. 같은 명령이 두 번 와도 한 행이다(이미 있으면 넘어가고 수에
        넣지 않는다). 대상(에어컨 · 노드 · 허브 · 회원 · 매장)이 지워져 못 넣는 행은 건너뛰고 로그만
        남기며, 그 행도 수에 넣지 않는다.

        Raises:
            그 밖의 저장소 오류(연결 끊김 등)는 그대로 올린다. 넣은 것이 없으니 호출부가 다시 넣어도 된다.
        """
        ...
