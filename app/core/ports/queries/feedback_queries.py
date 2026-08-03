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

from datetime import datetime
from typing import Protocol, Sequence, runtime_checkable

from app.core.ports.contracts.store import RecentEventSourceView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class FeedbackQueries(Protocol):
    def list_recent_event_sources(
        self,
        *,
        store_id: str,
        command_statuses: Sequence[str],
        command_types: Sequence[str],
        feedback_types: Sequence[str],
        limit: int,
        after: tuple[datetime, str, str] | None,
    ) -> list[RecentEventSourceView]:
        """그 매장의 최근 이벤트 원천을 최신순 한 페이지로 준다.

        **표시 대상 판정은 여전히 호출측 것이다** — 이 슬롯은 그 판정을 *값으로 받아* 술어로
        옮길 뿐이고, "무엇이 표시 대상인가" 는 한 줄도 안 정한다. 세 인자가 그 값이다.
        그래서 규칙의 정본은 호출부 상수 하나이고 SQL 에 사본이 안 생긴다.

        ⚠️ **거르기가 SQL 에서 일어나야 페이지네이션이 성립한다**(2026-08-03). 전 판본은
        거르지 않은 채 최신 500행을 잘라 주고 호출측이 파이썬에서 걸렀다. 그 500칸의 대부분을
        **표시 대상이 아닌 행**이 먹어서, 실측상 한 매장에서 표시 가능한 549건 중 68건까지만
        페이지가 넘어가고 **481건은 어떤 페이지로도 못 봤다.** 거르기와 자르기가 다른 층에
        있으면 자르는 쪽이 무엇을 자르는지 모른다.

        ⚠️ **`after` 는 정렬 키 한 지점이다**(`(created_at, source_type, source_id)`).
        그 지점보다 **과거**인 행만 준다 — 정렬이 `created_at DESC` 라 `<` 가 그 방향이다.
        `offset` 이 아니라 keyset 인 이유: 그 사이 새 이벤트가 들어와도 지점이 안 움직여
        페이지 경계에서 행이 겹치거나 빠지지 않는다. 클라이언트는 이 지점을 불투명 토큰으로
        받아 되돌려준다(`common/pagination.CursorCodec`).

        ⚠️ **정렬 튜플의 순서가 계약이다.** keyset 비교가 같은 순서를 쓰므로 한쪽만 바꾸면
        조용히 어긋난다 — 구현 주석에 그 짝이 적혀 있다.

        매장이 존재하지 않아도 예외를 던지지 않고 빈 리스트를 반환한다 — 이 메서드는
        매장 존재를 검증하지 않는다.

        Args:
            command_statuses: 표시 대상으로 볼 `device_commands.status` 목록.
            command_types: 표시 대상으로 볼 `device_commands.command_type` 목록.
            feedback_types: 표시 대상으로 볼 `comfort_feedback.feedback_type` 목록.
                빈 시퀀스를 주면 그 원천은 통째로 빠진다(전부 통과가 아니다).
        """
        ...
