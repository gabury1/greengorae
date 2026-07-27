"""FeedbackRepository 포트 — 손님 쾌적도 피드백 기록·조회 계약.

목적: comfort_feedback 쓰기와 그 피드백이 섞여 나오는 최근 이벤트 원천 조회를
      God 저장소(SensorRepository)에서 떼어내, feedback이 자기 계약으로 소유하는
      독립 driven 포트로 둔다.
주요 협력자:
  · 구현체 PostgresFeedbackRepository (outbound 어댑터).
  · CreateMobileFeedbackUsecase — 접수한 피드백을 이 계약으로 저장한다.
  · GetMobileRecentEventsUsecase — 최근 이벤트 원천을 이 계약으로 읽어 투영한다.
  · app.core.domain.models.ComfortFeedback (값 객체) / ports.read_models.store.RecentEventSourceView (read model).
"""

from typing import Protocol

from app.core.domain.models import ComfortFeedback
from app.core.ports.contracts.store import RecentEventSourceView


class FeedbackRepository(Protocol):
    """쾌적도 피드백 저장 + 최근 이벤트 원천 조회 계약."""

    def create_comfort_feedback(
        self,
        store_id: str,
        member_id: str,
        feedback_type: str,
    ) -> ComfortFeedback:
        """쾌적도 피드백 1건을 저장하고 저장된 값을 반환한다."""
        ...

    def list_mobile_recent_event_sources(self, store_id: str) -> list[RecentEventSourceView]:
        """매장의 최근 이벤트 원천(쾌적도 피드백 + 기기 명령)을 최신순으로 반환한다.

        두 원천을 한 목록으로 합쳐 주고, 표시 대상 선별·페이지네이션은 호출측이 한다.
        매장이 존재하지 않아도 예외를 던지지 않고 빈 리스트를 반환한다 — 이 메서드는
        매장 존재를 검증하지 않는다.
        """
        ...
