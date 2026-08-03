"""모바일 앱 '최근 이벤트' 피드 유스케이스."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.common.error import AppException, MobileErrorCode
from app.common.pagination import CursorCodec
from app.core.application.insights.recent_event_projection import FEEDBACK_PROJECTIONS, project
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.contracts.store import RecentEventSourceView
from app.core.ports.queries.feedback_queries import FeedbackQueries

# fields 순서는 어댑터의 ORDER BY·keyset 튜플과 같아야 한다.
RECENT_EVENTS_CURSOR = CursorCodec(
    fields=("created_at", "source_type", "source_id"),
    invalid=MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR,
)

DISPLAYABLE_COMMAND_STATUSES = ("ACKED",)
DISPLAYABLE_COMMAND_TYPES = ("IR_SEND",)
# 문구 테이블 키가 곧 표시 대상이다 — 목록을 두 벌 적지 않는다.
DISPLAYABLE_FEEDBACK_TYPES = tuple(FEEDBACK_PROJECTIONS)


def _decode_cursor(cursor: str) -> tuple[datetime, str, str]:
    key = RECENT_EVENTS_CURSOR.decode(cursor)
    try:
        created_at = datetime.fromisoformat(key["created_at"])
    except ValueError:
        raise AppException(MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR)
    return (created_at, key["source_type"], key["source_id"])


def _encode_cursor(source: RecentEventSourceView) -> str:
    return RECENT_EVENTS_CURSOR.encode(
        created_at=source.created_at.isoformat(),
        source_type=source.source_type,
        source_id=source.source_id,
    )


class RecentEventDetailRowResult(BaseModel):
    label: str
    value: str


class RecentEventResult(BaseModel):
    """필드 이름·순서가 곧 wire 계약이다. 앱이 event_type·status 를 enum 으로 파싱한다."""

    id: str
    event_type: str
    created_at: str
    location: Optional[str] = None
    action: str
    status: str
    title: str
    body: str
    detail_rows: list[RecentEventDetailRowResult] = Field(default_factory=list)


class RecentEventsPageResult(BaseModel):
    items: list[RecentEventResult] = Field(default_factory=list)
    next_cursor: Optional[str] = None


class GetMobileRecentEventsUsecase:
    def __init__(self, feedback_repository: FeedbackQueries):
        self.feedback_repository = feedback_repository

    def execute(self, session: MobileSession, limit: int, cursor: str | None) -> RecentEventsPageResult:
        after = _decode_cursor(cursor) if cursor else None
        # limit + 1 — 한 개가 더 오면 다음 페이지가 있다. 그 여분은 응답에서 자른다.
        sources = self.feedback_repository.list_recent_event_sources(
            store_id=session.store_id,
            command_statuses=DISPLAYABLE_COMMAND_STATUSES,
            command_types=DISPLAYABLE_COMMAND_TYPES,
            feedback_types=DISPLAYABLE_FEEDBACK_TYPES,
            limit=limit + 1,
            after=after,
        )
        has_more = len(sources) > limit
        page = sources[:limit]
        return RecentEventsPageResult(
            items=[self._result(source) for source in page],
            next_cursor=_encode_cursor(page[-1]) if has_more and page else None,
        )

    @staticmethod
    def _result(source: RecentEventSourceView) -> RecentEventResult:
        projected = project(source)
        created_at = source.created_at.isoformat()
        return RecentEventResult(
            id=f"{source.source_type}:{source.source_id}",
            event_type=projected.event_type,
            created_at=created_at,
            location=projected.location,
            action=projected.action,
            status=projected.status,
            title=projected.title,
            body=projected.body,
            detail_rows=[
                RecentEventDetailRowResult(label="발생 시각", value=created_at),
                *[RecentEventDetailRowResult(label=label, value=value) for label, value in projected.details],
            ],
        )
