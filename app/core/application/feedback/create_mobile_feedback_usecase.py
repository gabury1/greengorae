"""모바일 앱에서 올라온 손님 쾌적도 피드백(더워요/추워요/자동화 일시정지)을 접수하는 유스케이스.

핵심 책임:
- 외부 request.type 문자열을 도메인 feedback_type으로 매핑하고, 미지원 값이면 거부.
- 인증 세션(store_id·member_id)으로 `ComfortFeedback.record` 를 세워 영속화 포트에 위임
  — 생성 정본은 엔티티 팩토리다(식별자 발급·어휘 검증이 거기 있다).
- 접수 사실을 audit 로그 그룹으로 남겨 이력 추적 가능하게 함.

주요 협력자: FeedbackRepository(포트, 저장), MobileSession(인증 컨텍스트),
ComfortFeedback(도메인 모델, 반환), AppException/MobileErrorCode(크로스커팅 에러).
"""

import logging
from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MobileErrorCode
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models import ComfortFeedback
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.ports.repositories.feedback_repository import FeedbackRepository

logger = logging.getLogger(__name__)


# 외부 API의 완만한 요청 문자열 ↔ 도메인 어휘(FeedbackType)의 안티커럽션 매핑.
# 여기 없는 type은 곧 미지원 → 유효성 실패로 이어진다. 값이 엔티티 어휘를 직접
# 가리켜서, 전에 있던 "dict 값(raw str)과 DB CHECK가 각자"인 두 벌이 사라졌다.
FEEDBACK_TYPE_BY_REQUEST_TYPE = {
    "hot": FeedbackType.TOO_HOT,
    "cold": FeedbackType.TOO_COLD,
    "pause": FeedbackType.PAUSE_AUTOMATION,
}


class CreateMobileFeedbackUsecase:
    def __init__(
        self,
        feedback_repository: FeedbackRepository,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.feedback_repository = feedback_repository
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(clock 규약 §2·§3 — 엔티티·포트·
        # 어댑터는 시계를 주입받지 않는다).
        # ⚠️ 여기서 읽은 값은 `comfort_feedback.created_at` 에 **저장되지 않는다** — 그
        # 컬럼은 DB 시계를 유지한다(§6, 30분 창 비교 + 커서 정렬). `record` 가 `now` 를
        # 요구하므로 엔티티를 세우려면 읽어야 할 뿐이고, 저장된 시각은 저장소가
        # RETURNING 으로 되읽어 준다 — 아래 반환값이 그것이다.
        self.clock = clock

    def execute(self, session: MobileSession, request) -> ComfortFeedback:
        feedback_type = FEEDBACK_TYPE_BY_REQUEST_TYPE.get(request.type)
        # 매핑에 없는 type은 신뢰할 수 없는 외부 입력 → 저장 전에 400성 에러로 차단.
        if feedback_type is None:
            raise AppException(MobileErrorCode.INVALID_MOBILE_FEEDBACK_TYPE)
        # 생성 정본은 엔티티 팩토리다 — 식별자(uuid7) 발급과 `FeedbackType` 어휘 검증이
        # 거기 있다. DB CHECK(`ck_comfort_feedback_feedback_type`)는 같은 목록을 든 백스톱.
        # 세션의 식별자는 문자열(MobileSession 이 str 로 싣는다)이라 여기서 UUID 로 세운다.
        feedback = self.feedback_repository.create_comfort_feedback(
            ComfortFeedback.record(
                store_id=UUID(session.store_id),
                member_id=UUID(session.member_id),
                feedback_type=feedback_type,
                now=self.clock(),
            )
        )
        # audit 로그 그룹으로 분류해 "누가 언제 어떤 피드백을 냈나" 이력을 남긴다.
        # UUID 등은 로그 직렬화 안전을 위해 str로 캐스팅.
        logger.info(
            "모바일 피드백 접수",
            extra={
                "_obs": {
                    "event": "mobile_feedback",
                    "log_group": "audit",
                    "payload": {
                        "member_id": str(session.member_id),
                        "store_id": str(session.store_id),
                        "feedback_type": feedback_type,
                    },
                }
            },
        )
        return feedback
