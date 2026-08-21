"""ports · Repository — 손님 쾌적도 피드백 기록 계약(정본).

comfort_feedback 쓰기를 feedback 도메인이 자기 계약으로 소유하는 driven 포트다. 몸통은
비어 있다 — 어느 SQL 로 넣을지는 구현 어댑터가 진다.

주요 협력자:
  · 구현체 PostgresFeedbackRepository (outbound 어댑터).
  · CreateFeedbackUsecase — 접수한 피드백을 이 계약으로 저장한다.
  · app.core.domain.models.ComfortFeedback (엔티티).

최근 이벤트 원천 조회(`list_recent_event_sources`)는 두 원천을 UNION 하는 조인 투영이라
이 포트가 아니라 조회 포트 소관이다 —
app.core.ports.queries.feedback_queries.FeedbackQueries.
"""

from typing import Protocol
from uuid import UUID

from app.core.domain.models import ComfortFeedback


class FeedbackRepository(Protocol):
    def create(self, feedback: ComfortFeedback) -> ComfortFeedback:
        """쾌적도 피드백 1건을 저장하고 **저장된 값**을 반환한다 — 정본 C 슬롯.

        엔티티 이름을 메서드에 반복하지 않는 것이 정본 6슬롯의 모양이다 —
        이 포트가 다루는 엔티티는 `ComfortFeedback` 하나뿐이라 접미사가 정보를 안 준다.

        **입력은 엔티티다.** 식별자(uuid7)와 `FeedbackType` 어휘의 정본은
        `ComfortFeedback.record` 이고, 저장소는 걸러진 값을 옮기기만 한다. DB CHECK
        (`ck_comfort_feedback_feedback_type`)는 같은 목록을 들고 있는 **백스톱**이지 두 번째
        정본이 아니다.

        NOTE **엔티티가 유일한 생성 경로는 아니다.** `dev_seed.py` 가 `ComfortFeedbackRow` 를
        엔티티 없이 직접 INSERT 하며 `feedback_type` 을 raw 문자열로 박는다(dev 전용 ·
        `container` 가 무조건 배선하므로 `enable_dev_auth_token` 을 켠 환경에서는 도달한다).
        **어휘를 개명하면 그쪽도 함께 고쳐야 한다.** 생성 경로를 셀 때는
        `grep -rn "ComfortFeedbackRow" app/` 로 재라 — 이 문장이 아니라 그 명령이 정본이다.

        NOTE **`created_at` 은 엔티티가 들고 온 값을 쓰지 않는다.** `record(now=…)` 가 앱
        시계로 채워 오지만 저장소는 그 컬럼을 `.values()` 에 넣지 않아
        `server_default now()`(DB 시계)를 받는다 — 자동제어 중지 창 비교(창 길이는
        `store_pause_automation_window_minutes`, 기본 30분)와 커서 정렬이 DB
        시계에 매여 있기 때문이다(clock 규약 §4 (a)(b) · §6). 즉 **입력 엔티티의
        `created_at` 과 반환 엔티티의 `created_at` 은 다를 수 있고, 정본은 반환값(=DB가
        찍은 값)이다.** 이유는 어댑터 INSERT 옆과 `app/common/clock.py` 에 있다.
        """
        ...

    def find(self, *, store_id: UUID, feedback_id: UUID) -> ComfortFeedback | None:
        """접수된 피드백 한 건. 없거나 남의 매장 것이면 `None` — 정본 R 슬롯.

        **`store_id` 가 맨 앞·키워드 전용·기본값 없음**이다(fail-open 금지 · 정본은
        store_scope.py). 이 슬롯의 다른 인자가 클라이언트가 준 값이라 경계가 빠지면 남의
        매장 피드백이 그대로 나온다.

        **부재와 남의 매장 것을 가르지 않는다.** 가르면 id 를 넣어 보는 것만으로 그 id 의
        실재 여부가 매장 밖으로 샌다(존 갈래가 같은 자리에 같은 계약을 쓴다).

        **부재를 예외가 아니라 `None` 으로 말한다** — 번역을 지는 자리를 한 층 위
        (유즈케이스)로 고른 이 층의 계약이다.

        Args:
            store_id: 매장 경계. `comfort_feedback` 에 그 컬럼이 실재하므로 한 컬럼 술어다.
            feedback_id: 접수증이 실어 준 행 id.

        Returns:
            그 피드백. 없거나 경계 밖이면 `None`.
        """
        ...
