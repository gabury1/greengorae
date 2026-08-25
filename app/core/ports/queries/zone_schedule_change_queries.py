"""시간표 변경 이력 조회 포트(질의 계약) — 한 매장의 이력에 존 이름·회원 이름을 붙여 낸다.

정본 포트(`ports.repositories.zone_schedule_change_repository`)가 이력 엔티티를 묶음 단위로
주고받는 자리라면, 여기는 **운영자 추적 창구가 읽는 목록**이 온다. 엔티티 목록으로는 답할 수
없다 — 화면 한 줄이 *"홀 · 월 07:00 · 23→24℃ · 더워요 · 김사장"* 이라 존과 회원 두 표를
얹어야 하고, 그 이름을 엔티티가 품게 만들면 이력이 다른 테이블을 알게 된다.

**기존 `ZoneQueries` 에 얹지 않는다.** 그 파일이 적어 뒀다 — *"import-linter 독립성 계약이
파일 단위"* 다. 축을 얹으면 계약 노드 하나가 존 조회와 이력 조회를 함께 뜻하게 되고, 둘 중
하나가 남의 어댑터를 import 해도 계약이 그것을 교차로 못 본다. 파일이 갈려 있어야 그 검사가
성립한다(형제 조회 포트 `ZoneModeQueries` 가 같은 자리·같은 근거).

- 구현체는 `PostgresZoneScheduleChangeQueries`(outbound 어댑터) — 정본 구현
  (`PostgresZoneScheduleChangeRepository`)과 **파일이 갈려 있다.** 서로 import 하지 않는다.
- 반환 read model 은 `app.core.ports.contracts.zone` 에 있다.

**경계 인자가 키워드 전용이다.** 형제 조회 포트(`ZoneQueries`)는 위치 인자를 유지하는데
(조회 갈래 전체를 함께 옮기는 것은 별건이다), 이 포트는 `FeedbackQueries.
list_recent_event_sources` 쪽 철자를 따른다 — 인자가 셋이고 그중 둘이 페이지를 정하는 축이라
위치로 세면 순서가 곧 의미가 된다.
"""

from datetime import datetime
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.contracts.zone import ZoneScheduleChangeView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ZoneScheduleChangeQueries(Protocol):
    def list_changes(
        self,
        *,
        store_id: UUID,
        limit: int,
        after: tuple[datetime, UUID] | None,
    ) -> list[ZoneScheduleChangeView]:
        """그 매장의 시간표 변경 이력을 **최신순 한 페이지**로 준다.

        `OPERATOR` 와 `FEEDBACK` 이 한 목록에 섞여 뜬다 — 어휘로 거르는 축을 안 연다.
        사장님 눈에는 우리가 고친 것과 자기가 누른 것이 구분되지 않으므로, 둘이 같은 목록에
        떠야 *"사장님이 누른 것 vs 우리가 고친 것"* 이 갈린다. 거르는 화면이 생기면 그때
        `UNSET` 기본값으로 축을 연다(`None` 은 SQL NULL 이라 뜻이 다르다 — store_scope.py 의
        3어휘 규약).

        **존이 지워진 이력도 뜬다.** `zone_id` 가 NULL 인 행이 그것이고, 그때 존 이름은
        `None` 이다 — 목록에서 빼면 *"존을 지웠더니 그 존을 고친 기록이 통째로 사라졌다"* 가
        되어 이력을 남긴 이유가 무너진다. 그래서 존 조인은 **왼쪽 조인**이다. 회원 조인도
        같다 — 이관·시스템이 만든 행에는 누른 사람이 없다.

        NOTE **`after` 는 정렬 키 한 지점이다**(`(created_at, id)`). 그 지점보다 **과거**인
        행만 준다 — 정렬이 `created_at DESC` 라 `<` 가 그 방향이다. `offset` 이 아니라
        keyset 인 이유: 그 사이 새 이력이 들어와도 지점이 안 움직여 페이지 경계에서 행이
        겹치거나 빠지지 않는다. 클라이언트는 이 지점을 불투명 토큰으로 받아 되돌려준다
        (`common/pagination.CursorCodec`).

        NOTE **정렬 튜플의 순서가 계약이다.** keyset 비교가 같은 순서를 쓰므로 한쪽만 바꾸면
        조용히 어긋난다 — 구현 주석에 그 짝이 적혀 있다. `created_at` 만으로 정렬하면 **한
        묶음의 행들이 전부 같은 시각이라**(한 트랜잭션의 DB 시계 하나) 그 안의 순서를
        Postgres 가 약속하지 않는다. 이 표에서는 그 동점이 예외가 아니라 정상이고, 그래서
        동점 키(`id`)가 있어야 페이지가 성립한다.

        Args:
            store_id: 매장 경계. **맨 앞·키워드 전용·기본값 없음**이다(fail-open 금지).
                이 테이블에는 그 컬럼이 실재하므로 경계가 한 컬럼 술어로 걸린다.
            limit: 한 페이지 행 수. 술어가 아니라 `LIMIT` 절이라 생략하면 좁히기가 사라지는
                것이 아니라 **상한이 사라진다** — 그래서 기본값을 안 준다.
            after: 이 지점 다음(=더 과거)부터. 첫 페이지는 `None` 이다.

        Returns:
            투영 목록, 최신순. 매장이 없어도 빈 목록이다 — 존재 판정은 이 슬롯의 일이
            아니다(형제 조회 포트와 같은 계약: 조회는 예외 없이 패스스루).
        """
        ...
