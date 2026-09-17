"""application · Usecase — 운영자가 보는 '시간표 변경 추적' 한 페이지.

*"무엇이 언제 왜 바뀌었나"* 를 한 목록으로 낸다. 사장님이 누르거나 고친 것(`FEEDBACK`·
`FEEDBACK_EXPAND`·`OWNER`)과 우리가 고친 것(`OPERATOR`)이 **한 목록에 섞여** 뜨는 것이
요점이다 — 사장님 눈에는 둘이 구분되지 않으므로, 갈라 두면 *"우리는 안 건드렸다"* 를
증명할 방법이 사라진다(스펙 §3.2 가 `OPERATOR` 를 반드시 남기라 한 이유가 그것이다).

**여기가 `insights/` 인 이유** — 읽기 집계는 소유 엔티티가 아니다(R2). 이 목록의 한 줄은
이력 한 행에 존 이름과 회원 이름을 얹은 투영이라 어느 한 엔티티의 것이 아니고, 폴더를
소유 엔티티(`zone/`)로 잡으면 그 갈래가 자기 표가 아닌 두 표를 함께 읽는 창구를 안게 된다.
형제(`GetRecentEventsUsecase`)가 같은 자리에 같은 근거로 서 있다.

- 커서를 정렬 키로 풀어 조회 포트에 넘기고, 받은 투영을 화면 모양으로 옮긴 뒤 다음 커서를
  붙인다. 형제와 같은 양식이다.
- 맡길 도메인 서비스가 없다 — 여기에 업무 판정이 없다.
- 트랜잭션을 열지 않는다. 조회뿐이라 쓰기 경계가 없다.
- 매장 실재를 안 묻는다. 조회 포트가 *"매장이 없어도 빈 목록"* 으로 답하는 계약이고
  (그 포트 docstring), 형제 목록 창구들(`ListZonesUsecase`·`GetSensorReadingLogsUsecase`)도
  같은 자리에서 안 묻는다 — 여기서만 물으면 존재 판정이 창구마다 갈린다.
- NOTE `ZONE_SCHEDULE_CHANGES_CURSOR.fields` 는 어댑터의 `ORDER BY`·keyset 튜플과 **같은
  순서**여야 한다. 어긋나면 커서가 엉뚱한 지점을 가리켜 페이지가 겹치거나 건너뛴다 — 짝은
  `postgres_zone_schedule_change_queries.list_changes` 다.
"""

from datetime import datetime, time
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.common.error import AppException, ZoneErrorCode
from app.common.pagination import CursorCodec
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.ports.contracts.zone import ZoneScheduleChangeView
from app.core.ports.queries.zone_schedule_change_queries import ZoneScheduleChangeQueries

# 동점 키(`id`)가 **필수**다 — 한 묶음의 행들이 전부 같은 `created_at` 을 갖는다(한
# 트랜잭션의 DB 시계 하나). 시각만으로 자르면 그 안의 차례를 Postgres 가 약속하지 않아
# 페이지 경계에서 행이 겹치거나 빠진다.
ZONE_SCHEDULE_CHANGES_CURSOR = CursorCodec(
    fields=("created_at", "id"),
    temporal=("created_at",),
    invalid=ZoneErrorCode.INVALID_ZONE_SCHEDULE_CHANGES_CURSOR,
)


class ZoneScheduleChangeResult(BaseModel):
    """추적 목록 한 줄 — *"홀 · 월 07:00 · 23 → 24℃ · 더워요 · 김사장"*.

    **Result 는 usecase 파일 안이 자리다**(형제 `RecentEventResult` 와 같은 규약).

    투영(`ZoneScheduleChangeView`)을 그대로 흘리지 않는다 — 흘리면 포트 계약이 곧 API
    계약이 되어, 조인 하나를 늘리는 날 대시보드가 함께 깨진다.

    **이름 둘 다 비어 있을 수 있다.** 존이 지워지면 `zone_id` 와 `zone_name` 이 함께 비고,
    이관·시스템이 만든 행에는 누른 사람이 없다. 그때도 목록에서 빼지 않는다 — 빼면
    *"존을 지웠더니 그 존을 고친 기록이 통째로 사라졌다"* 가 된다.
    """

    model_config = ConfigDict(frozen=True)

    id: UUID
    # 한 번의 저장이 남긴 행들의 묶음. 화면이 *"이 셋은 한 번에 바뀌었다"* 를 묶어 그리는 축이다.
    group_id: UUID
    zone_id: Optional[UUID] = None
    zone_name: Optional[str] = None

    # 바뀐 전환점의 좌표 — **전·후 두 벌이다.** 한쪽이 통째로 비어 있는 것이 생성·삭제이고,
    # 둘 다 있고 다른 것이 이동이다. 시간표 화면과 같은 어휘라 사람이 대조할 수 있다.
    before_iso_weekday: Optional[int] = None  # 1=월 … 7=일
    before_at: Optional[time] = None
    after_iso_weekday: Optional[int] = None
    after_at: Optional[time] = None

    # 좌표 두 벌을 한 낱말로 요약한다. `after_c` 만 빈 것이 *"끄기로 바꿨다"*(`UPDATED`)이고
    # `after_at` 까지 빈 것이 *"전환점을 지웠다"*(`DELETED`)다.
    kind: ScheduleChangeKind
    before_c: Optional[int] = None
    after_c: Optional[int] = None
    cause: ScheduleChangeCause

    actor_member_id: Optional[UUID] = None
    actor_name: Optional[str] = None
    created_at: datetime

    @classmethod
    def of(cls, view: ZoneScheduleChangeView) -> "ZoneScheduleChangeResult":
        """조회 투영에서 화면 모양으로 옮긴다 — 필요한 것만 골라서."""
        return cls(
            id=view.id,
            group_id=view.group_id,
            zone_id=view.zone_id,
            zone_name=view.zone_name,
            before_iso_weekday=view.before_iso_weekday,
            before_at=view.before_at,
            after_iso_weekday=view.after_iso_weekday,
            after_at=view.after_at,
            kind=view.kind,
            before_c=view.before_c,
            after_c=view.after_c,
            cause=view.cause,
            actor_member_id=view.actor_member_id,
            actor_name=view.actor_name,
            created_at=view.created_at,
        )


class ZoneScheduleChangesPageResult(BaseModel):
    """`ListZoneScheduleChangesUsecase.execute` 의 반환 — 추적 목록 한 페이지."""

    model_config = ConfigDict(frozen=True)

    items: list[ZoneScheduleChangeResult] = Field(default_factory=list)  # 최신순. limit 을 안 넘는다
    next_cursor: Optional[str] = None  # 다음 요청에 그대로 되돌려준다. 없으면 마지막 페이지다


class ListZoneScheduleChangesUsecase:
    """한 매장의 시간표 변경 이력을 최신순 한 페이지로 낸다."""

    def __init__(self, zone_schedule_change_queries: ZoneScheduleChangeQueries):
        self.zone_schedule_change_queries = zone_schedule_change_queries

    def execute(self, *, store_id: UUID, limit: int, cursor: str | None) -> ZoneScheduleChangesPageResult:
        """추적 목록 한 페이지와 다음 지점을 준다.

        1. 커서가 있으면 정렬 키로 푼다. 없으면 맨 앞(가장 최근)부터다.
        2. 조회 포트에 `limit + 1` 건을 청한다 — 그 한 건이 *"다음이 있다"* 의 근거다.
        3. 여분 한 건이 왔는지로 다음 페이지 유무를 보고, 그 여분은 잘라낸다.
        4. 남은 행을 화면 모양으로 옮기고, 다음 페이지가 있으면 마지막 행을 커서로 싣는다.

        Args:
            store_id: 매장 경계. 이력 표의 컬럼 하나로 걸린다.
            limit: 한 페이지에 실을 최대 건수.
            cursor: 직전 페이지가 준 `next_cursor`. 첫 페이지면 `None`.

        Returns:
            이 페이지의 항목과 다음 커서. 더 볼 것이 없으면 `next_cursor` 가 `None` 이다.

        Raises:
            AppException: 커서가 어긋나면 `INVALID_ZONE_SCHEDULE_CHANGES_CURSOR`.
        """
        # 1 첫 페이지엔 커서가 없다 — 없는 값을 디코드하면 여기서 바로 터진다.
        after = self._decode(cursor)

        # 2 `limit`+1 개를 청해야 다음 페이지 유무를 별도 조회 없이 알 수 있다.
        views = self.zone_schedule_change_queries.list_changes(
            store_id=store_id, limit=limit + 1, after=after
        )

        # 3 여분 행을 그대로 두면 응답이 `limit` 을 넘어 화면의 페이지 크기 가정이 깨진다.
        has_more = len(views) > limit
        page = views[:limit]

        # 4 `next_cursor` 를 항상 실으면 화면이 끝난 뒤에도 다음 페이지를 계속 청한다.
        return ZoneScheduleChangesPageResult(
            items=[ZoneScheduleChangeResult.of(view) for view in page],
            next_cursor=(
                ZONE_SCHEDULE_CHANGES_CURSOR.encode(
                    created_at=page[-1].created_at.isoformat(),
                    id=str(page[-1].id),
                )
                if has_more and page
                else None
            ),
        )

    @staticmethod
    def _decode(cursor: str | None) -> tuple[datetime, UUID] | None:
        """커서를 조회 포트가 받는 정렬 키로 푼다 — 동점 키를 `UUID` 로 세우는 자리다.

        코덱은 `temporal` 만 되돌리고 나머지는 문자열로 준다(`CursorCodec.decode_key`).
        그 문자열을 여기서 `UUID` 로 세우는 것은 포트가 그 타입을 계약으로 들고 있어서이고,
        세우다 터지는 것은 **손상된 커서**라 커서 어휘로 접는다 — 안 접으면 위조된 토큰
        하나가 무번역 500 으로 나간다.

        Raises:
            AppException: 커서가 어긋나면 `INVALID_ZONE_SCHEDULE_CHANGES_CURSOR`.
        """
        if not cursor:
            return None
        created_at, raw_id = ZONE_SCHEDULE_CHANGES_CURSOR.decode_key(cursor)
        try:
            return created_at, UUID(raw_id)
        except ValueError as error:
            raise AppException(ZoneErrorCode.INVALID_ZONE_SCHEDULE_CHANGES_CURSOR) from error
