"""domain/models/feedback — ComfortFeedback 엔티티가 흡수한 규칙 테스트.

어휘(TOO_HOT/TOO_COLD/PAUSE_AUTOMATION)가 usecase 의 dict 값(raw str)과 DB CHECK
둘로 갈려 있었다. 어느 쪽에도 참조하는 정본이 없었다.
"""

from datetime import datetime, timezone
from uuid import uuid4

from app.core.domain.models.feedback.comfort_feedback import ComfortFeedback
from app.core.domain.models.feedback.enums import FeedbackType


NOW = datetime(2026, 7, 30, 12, 0, tzinfo=timezone.utc)
STORE_ID = uuid4()
MEMBER_ID = uuid4()


class TestRecord:
    def test_필수_값으로_기록된다(self):
        feedback = ComfortFeedback.record(
            store_id=STORE_ID,
            member_id=MEMBER_ID,
            feedback_type=FeedbackType.TOO_HOT,
            now=NOW,
        )
        assert feedback.store_id == STORE_ID
        assert feedback.member_id == MEMBER_ID
        assert feedback.feedback_type is FeedbackType.TOO_HOT
        assert feedback.created_at == NOW

    def test_식별자는_스스로_만든다(self):
        def make():
            return ComfortFeedback.record(
                store_id=STORE_ID, member_id=MEMBER_ID, feedback_type=FeedbackType.TOO_COLD, now=NOW
            )

        assert make().id != make().id

    def test_문자열로_와도_어휘로_승격된다(self):
        # 저장소가 아직 raw str 을 돌려준다 — StrEnum 이라 그대로 성립한다.
        feedback = ComfortFeedback.record(
            store_id=STORE_ID, member_id=MEMBER_ID, feedback_type="PAUSE_AUTOMATION", now=NOW
        )
        assert feedback.feedback_type is FeedbackType.PAUSE_AUTOMATION


class TestVocabulary:
    def test_DB_CHECK와_같은_세_값이다(self):
        assert {t.value for t in FeedbackType} == {"TOO_HOT", "TOO_COLD", "PAUSE_AUTOMATION"}
