"""FeedbackRepository 포트 — 손님 쾌적도 피드백 기록 계약(정본).

목적: comfort_feedback 쓰기를 God 저장소(SensorRepository)에서 떼어내, feedback이
      자기 계약으로 소유하는 독립 driven 포트로 둔다.
주요 협력자:
  · 구현체 PostgresFeedbackRepository (outbound 어댑터).
  · CreateMobileFeedbackUsecase — 접수한 피드백을 이 계약으로 저장한다.
  · app.core.domain.models.ComfortFeedback (엔티티).

최근 이벤트 원천 조회(`list_mobile_recent_event_sources`)는 두 원천을 UNION하는
조인 투영이라 조회 포트로 갈라졌다 — app.core.ports.queries.feedback_queries.FeedbackQueries.
"""

from typing import Protocol

from app.core.domain.models import ComfortFeedback


class FeedbackRepository(Protocol):
    """쾌적도 피드백 저장 계약."""

    def create_comfort_feedback(
        self,
        store_id: str,
        member_id: str,
        feedback_type: str,
    ) -> ComfortFeedback:
        """쾌적도 피드백 1건을 저장하고 저장된 값을 반환한다.

        `created_at` 은 **DB 시계**(`server_default now()`)다. 호출자가 시각을 주지
        않고, 앞으로 C 슬롯(`create(feedback) -> ComfortFeedback`)이 엔티티를 받게
        돼도 이 컬럼은 앱 시계로 옮기지 않는다 — 30분 중지 창 비교와 커서 정렬이
        DB 시계에 매여 있다. 이유는 어댑터 INSERT 옆과
        `app/common/clock.py` 의 clock 주입 규약(§4·§6)에 있다.
        """
        ...
