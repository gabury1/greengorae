"""application · Usecase — 모바일 '최근 이벤트' 피드 한 페이지."""

from typing import Optional

from pydantic import BaseModel, Field

from app.common.error import MobileErrorCode
from app.common.pagination import CursorCodec
from app.core.application.insights.helpers.recent_event_projection import FEEDBACK_PROJECTIONS, project
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.contracts.store import RecentEventSourceView
from app.core.ports.queries.feedback_queries import FeedbackQueries

RECENT_EVENTS_CURSOR = CursorCodec(
    fields=("created_at", "source_type", "source_id"),
    temporal=("created_at",),
    invalid=MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR,
)

DISPLAYABLE_COMMAND_STATUSES = ("ACKED",)
DISPLAYABLE_COMMAND_TYPES = ("IR_SEND",)
# 문구 테이블 키가 곧 표시 대상이다 — 목록을 두 벌 적지 않는다.
DISPLAYABLE_FEEDBACK_TYPES = tuple(FEEDBACK_PROJECTIONS)


class RecentEventDetailRowResult(BaseModel):
    """이벤트를 펼쳤을 때 보이는 상세 한 줄. `RecentEventResult` 가 품는다."""

    label: str  # "발생 시각"·"대상"·"동작"·"설정 온도"·"상태" 중 하나. 없는 줄은 빠진다
    value: str  # 이미 다듬어진 문자열("26도"·"적용 완료"). 숫자·코드값이 오지 않는다


class RecentEventResult(BaseModel):
    """피드에 뜨는 이벤트 한 건. `RecentEventsPageResult` 가 품는다.

    NOTE **필드 이름·순서가 곧 wire 계약이다.** 앱이 `event_type`·`status` 를 enum 으로 파싱하므로
    그 두 값은 새로 늘릴 때도 앱의 폴백(`unknown`)에 걸린다는 것을 확인하고 늘린다. 나머지
    문구는 앱이 그대로 그리기만 해서 자유롭다.
    """

    id: str  # "<원천 테이블>:<행 id>" — 두 원천을 섞으므로 행 id 만으로는 겹친다
    event_type: str  # automation_applied · comfort_feedback_reflected
    created_at: str  # UTC 오프셋이 붙은 ISO 8601. 정렬 기준이자 커서가 나르는 값
    location: Optional[str] = None  # 에어컨 설치 위치("1층 홀"). 쾌적도 피드백이면 언제나 없다
    action: str  # 한 줄 요약("자동제어가 난방 26도로 설정"). 셋 중 제일 짧다
    status: str  # applied(자동제어가 적용됨) · reflected(사용자 요청이 반영됨)
    title: str  # 한 문장 제목. 자동제어 명령은 설정이 무엇이든 이 줄이 같다
    body: str  # 제목보다 자세한 한 문장
    detail_rows: list[RecentEventDetailRowResult] = Field(default_factory=list)  # 첫 줄은 늘 발생 시각


class RecentEventsPageResult(BaseModel):
    """`GetRecentEventsUsecase.execute` 의 반환 — 피드 한 페이지."""

    items: list[RecentEventResult] = Field(default_factory=list)  # 최신순. 요청한 limit 을 안 넘는다
    next_cursor: Optional[str] = None  # 다음 요청에 그대로 되돌려준다. 없으면 마지막 페이지다


class GetRecentEventsUsecase:
    """쾌적도 피드백과 자동제어 명령을 한 줄기로 합쳐, 모바일 '최근 이벤트' 피드 한 페이지를 만든다."""

    def __init__(self, feedback_repository: FeedbackQueries):
        self.feedback_repository = feedback_repository

    def execute(self, session: MobileSession, limit: int, cursor: str | None) -> RecentEventsPageResult:
        """피드 한 페이지를 만든다.

        1. 커서가 있으면 정렬 키로 푼다. 없으면 맨 앞부터다.
        2. 조회 포트에 표시 대상과 시작 지점을 주고 `limit + 1` 건을 청한다.
        3. 여분 한 건이 왔는지로 다음 페이지 유무를 보고, 그 여분은 잘라낸다.
        4. 남은 행을 문구 헬퍼로 옮기고, 다음 페이지가 있으면 마지막 행을 커서로 싣는다.

        Args:
            session: 모바일 세션. 매장 경계는 여기 담긴 `store_id` 로만 건다.
            limit: 한 페이지에 실을 최대 건수.
            cursor: 직전 페이지가 준 `next_cursor`. 첫 페이지면 `None`.
        Returns:
            이 페이지의 항목과 다음 커서. 더 볼 것이 없으면 `next_cursor` 가 `None` 이다.
        Raises:
            AppException: 커서가 어긋날 때(`INVALID_MOBILE_RECENT_EVENTS_CURSOR`).
        """
        # 1 첫 페이지엔 커서가 없다 — 없는 값을 디코드하면 여기서 바로 터진다
        after = RECENT_EVENTS_CURSOR.decode_key(cursor) if cursor else None

        # 2 `limit`+1 개를 청해야 다음 페이지 유무를 별도 조회 없이 알 수 있다
        sources = self.feedback_repository.list_recent_event_sources(
            store_id=session.store_id,
            command_statuses=DISPLAYABLE_COMMAND_STATUSES,
            command_types=DISPLAYABLE_COMMAND_TYPES,
            feedback_types=DISPLAYABLE_FEEDBACK_TYPES,
            limit=limit + 1,
            after=after,
        )

        # 3 여분 행을 그대로 두면 응답이 `limit` 을 넘어 앱의 페이지 크기 가정이 깨진다
        has_more = len(sources) > limit
        page = sources[:limit]

        # 4 `next_cursor` 를 항상 실으면 앱이 끝난 뒤에도 다음 페이지를 계속 청한다
        return RecentEventsPageResult(
            items=[self._result(source) for source in page],
            next_cursor=(
                RECENT_EVENTS_CURSOR.encode(
                    created_at=page[-1].created_at.isoformat(),
                    source_type=page[-1].source_type,
                    source_id=page[-1].source_id,
                )
                if has_more and page
                else None
            ),
        )

    @staticmethod
    def _result(source: RecentEventSourceView) -> RecentEventResult:
        """문장은 헬퍼가 만들고, 여기서는 원천에서 그대로 오는 값(`id`·발생 시각)을 얹는다.

        상세 줄의 첫 줄은 항상 발생 시각이다. 포트가 모르는 원천을 주면 `project` 가 던진다.
        """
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
