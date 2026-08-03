"""application · Usecase — 모바일 '최근 이벤트' 피드 한 페이지.

매장의 쾌적도 피드백과 자동제어 명령을 한 줄기 타임라인으로 합쳐, 앱이 무한 스크롤로 읽을
한 페이지를 만든다. 여기서 지는 것은 **무엇을 보여줄지와 어디부터 보여줄지**뿐이고, 두 원천을
합쳐 정렬해 오는 일은 조회 포트가, 한 행을 사람이 읽는 문장으로 옮기는 일은
`recent_event_projection` 이 진다.

- 커서를 정렬 키로 풀어 조회 포트에 넘기고, 받은 원천을 문구 헬퍼로 옮긴 뒤 다음 커서를 붙인다.
- 맡길 도메인 서비스가 없다. 여기에 업무 판정이 없기 때문이다 — 표시 대상 세 상수는 규칙이
  아니라 이 화면의 표시 정책이다. 판정이 자라면 그때는 도메인 서비스가 자리다.
- 트랜잭션을 열지 않는다. 조회뿐이라 쓰기 경계가 없다.
- NOTICE `RECENT_EVENTS_CURSOR.fields` 는 어댑터의 `ORDER BY`·keyset 튜플과 **같은 순서**여야 한다.
  어긋나면 커서가 엉뚱한 지점을 가리켜 페이지가 겹치거나 건너뛴다 — 짝은
  `postgres_feedback_queries.list_recent_event_sources` 다.
"""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field

from app.common.error import AppException, MobileErrorCode
from app.common.pagination import CursorCodec
from app.core.application.insights.recent_event_projection import FEEDBACK_PROJECTIONS, project
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.contracts.store import RecentEventSourceView
from app.core.ports.queries.feedback_queries import FeedbackQueries

RECENT_EVENTS_CURSOR = CursorCodec(
    fields=("created_at", "source_type", "source_id"),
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

    NOTICE **필드 이름·순서가 곧 wire 계약이다.** 앱이 `event_type`·`status` 를 enum 으로 파싱하므로
    그 두 값은 새로 늘릴 때도 앱의 폴백(`unknown`)에 걸린다는 것을 확인하고 늘린다. 나머지
    문구는 앱이 그대로 그리기만 해서 자유롭다.
    """

    id: str  # "<원천 테이블>:<행 id>" — 두 원천을 섞으므로 행 id 만으로는 겹친다
    event_type: str  # automation_applied · comfort_feedback_reflected · automation_pause_reflected
    created_at: str  # UTC 오프셋이 붙은 ISO 8601. 정렬 기준이자 커서가 나르는 값
    location: Optional[str] = None  # 에어컨 설치 위치("1층 홀"). 쾌적도 피드백이면 언제나 없다
    action: str  # 한 줄 요약("자동제어가 난방 26도로 설정"). 셋 중 제일 짧다
    status: str  # applied(자동제어가 적용됨) · reflected(사용자 요청이 반영됨)
    title: str  # 한 문장 제목. 자동제어 명령은 설정이 무엇이든 이 줄이 같다
    body: str  # 제목보다 자세한 한 문장
    detail_rows: list[RecentEventDetailRowResult] = Field(default_factory=list)  # 첫 줄은 늘 발생 시각


class RecentEventsPageResult(BaseModel):
    """`GetMobileRecentEventsUsecase.execute` 의 반환 — 피드 한 페이지."""

    items: list[RecentEventResult] = Field(default_factory=list)  # 최신순. 요청한 limit 을 안 넘는다
    next_cursor: Optional[str] = None  # 다음 요청에 그대로 되돌려준다. 없으면 마지막 페이지다


class GetMobileRecentEventsUsecase:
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
        after = self._decode_cursor(cursor) if cursor else None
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
            next_cursor=self._encode_cursor(page[-1]) if has_more and page else None,
        )

    @staticmethod
    def _decode_cursor(cursor: str) -> tuple[datetime, str, str]:
        """커서를 조회 포트가 받는 정렬 키 튜플로 푼다.

        `CursorCodec` 은 값이 문자열인지까지만 본다. **시각으로 읽히는지**를 여기서 보는 이유는
        어떤 필드가 시각인지 아는 쪽이 규격을 가진 이쪽뿐이기 때문이다.

        Args:
            cursor: 클라이언트가 되돌려준 토큰. 신뢰하지 않는다.
        Returns:
            어댑터의 keyset 비교와 같은 순서인 `(created_at, source_type, source_id)`.
        Raises:
            AppException: 토큰이 어긋나거나 `created_at` 이 ISO 시각이 아닐 때.
        """
        key = RECENT_EVENTS_CURSOR.decode(cursor)
        try:
            created_at = datetime.fromisoformat(key["created_at"])
        except ValueError:
            raise AppException(MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR)
        return (created_at, key["source_type"], key["source_id"])

    @staticmethod
    def _encode_cursor(source: RecentEventSourceView) -> str:
        """이 원천 행을 다음 페이지의 시작 지점으로 싣는다.

        Args:
            source: 이번 페이지의 **마지막** 행. 다음 페이지는 이 지점 다음부터 읽는다.
        Returns:
            클라이언트가 그대로 되돌려줄 토큰.
        """
        return RECENT_EVENTS_CURSOR.encode(
            created_at=source.created_at.isoformat(),
            source_type=source.source_type,
            source_id=source.source_id,
        )

    @staticmethod
    def _result(source: RecentEventSourceView) -> RecentEventResult:
        """원천 한 행을 앱이 그릴 이벤트 한 건으로 조립한다.

        문장은 헬퍼가 만들고, 여기서는 원천에서 그대로 오는 값(`id`·발생 시각)을 얹는다 —
        그 둘은 옮길 것이 없어 문구 헬퍼가 알 필요가 없다.

        Args:
            source: 조회 포트가 준 원천 한 행.
        Returns:
            상세 줄의 첫 줄은 항상 발생 시각이고, 그 아래는 원천 종류마다 다르다.
        Raises:
            AssertionError: 포트가 모르는 `source_type` 을 줬을 때(`project` 가 던진다).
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
