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

    def create(self, feedback: ComfortFeedback) -> ComfortFeedback:
        """쾌적도 피드백 1건을 저장하고 **저장된 값**을 반환한다 — 정본 C 슬롯.

        구 이름은 `create_comfort_feedback`. **개명이고 계약·로직은 그대로다**(배치표 §8).
        엔티티 이름을 메서드에 반복하지 않는 것이 정본 6슬롯의 모양이다 —
        이 포트가 다루는 엔티티는 `ComfortFeedback` 하나뿐이라 접미사가 정보를 안 준다.

        **입력은 엔티티다.** 전에는 `(store_id: str, member_id: str, feedback_type: str)`
        셋을 받아, 식별자 발급(uuid7)이 어댑터에 있었고 이 계약에는 어휘 제약이 없었다
        (`feedback_type: str`) — 지키던 것은 DB CHECK
        (`ck_comfort_feedback_feedback_type`)의 IntegrityError 와, 운영 경로에서
        usecase 의 안티커럽션 매핑(`FEEDBACK_TYPE_BY_REQUEST_TYPE`, 값이 이미
        `FeedbackType`)이었다. 그래서 `ComfortFeedback.record` 의 프로덕션 호출부가
        0이었다. 지금은 **운영 경로**가 그 팩토리를 타므로 식별자 규칙과 `FeedbackType`
        어휘의 정본이 엔티티다. DB CHECK 는 같은 목록을 들고 있는 **백스톱**이지 두 번째
        정본이 아니다.

        ⚠️ **"유일한 생성 경로"는 아니다.** `dev_seed.py` 가 `ComfortFeedbackRow` 를 엔티티
        없이 직접 INSERT 하며 `feedback_type` 을 raw 문자열로 박는다(dev 전용 · `container` 가
        무조건 배선하므로 `enable_dev_auth_token` 을 켠 환경에서는 도달한다).
        **어휘를 개명하면 그쪽도 함께 고쳐야 한다.** 생성 경로를 셀 때는
        `grep -rn "ComfortFeedbackRow" app/` 로 재라 — 이 문장이 아니라 그 명령이 정본이다.

        ⚠️ **`created_at` 은 엔티티가 들고 온 값을 쓰지 않는다.** `record(now=…)` 가 앱
        시계로 채워 오지만 저장소는 그 컬럼을 `.values()` 에 넣지 않아
        `server_default now()`(DB 시계)를 받는다 — 자동제어 중지 창 비교(창 길이는
        `store_pause_automation_window_minutes`, 기본 30분)와 커서 정렬이 DB
        시계에 매여 있기 때문이다(clock 규약 §4 (a)(b) · §6). 즉 **입력 엔티티의
        `created_at` 과 반환 엔티티의 `created_at` 은 다를 수 있고, 정본은 반환값(=DB가
        찍은 값)이다.** 이유는 어댑터 INSERT 옆과 `app/common/clock.py` 에 있다.
        """
        ...
