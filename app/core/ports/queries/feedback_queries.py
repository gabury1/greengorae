"""피드백 조회 포트(질의 계약) — 엔티티 하나로 답할 수 없는 투영만 진다.

정본 포트(`ports.repositories.feedback_repository.FeedbackRepository`)가 쾌적도 피드백
엔티티를 주고받는 자리라면, 여기는 서로 다른 두 원천(comfort_feedback + device_commands)을
UNION으로 합치고 표시용 위치 이름(에어컨/노드의 install_location)까지 붙여 내는 조인
투영이 온다 — ComfortFeedback 엔티티 리스트로는 답할 수 없다.

- 구현체는 PostgresFeedbackQueries(outbound 어댑터) — 정본 구현(PostgresFeedbackRepository)과
  파일이 갈려 있다(import-linter 독립성 계약이 파일 단위라 서로 import 하지 않는다).
- 소비자는 GetMobileRecentEventsUsecase(모바일 '최근 이벤트' 피드).
- 반환 read model은 app.core.ports.contracts.store에 있다.
"""

from typing import Protocol, runtime_checkable

from app.core.ports.contracts.store import RecentEventSourceView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class FeedbackQueries(Protocol):
    def list_mobile_recent_event_sources(self, store_id: str) -> list[RecentEventSourceView]:
        """매장의 최근 이벤트 원천(쾌적도 피드백 + 기기 명령)을 최신순으로 반환한다.

        두 원천을 한 목록으로 합쳐 주고, 표시 대상 선별·페이지네이션은 호출측이 한다.
        매장이 존재하지 않아도 예외를 던지지 않고 빈 리스트를 반환한다 — 이 메서드는
        매장 존재를 검증하지 않는다.
        """
        ...
