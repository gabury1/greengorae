"""application · Usecase — 손님이 누른 쾌적도 피드백 한 건을 접수한다.

앱의 "더워요 / 추워요 / 자동제어 중지" 버튼이 여기로 온다. 하는 일은 세션이 가리키는 매장·회원
아래로 피드백 한 줄을 원장에 남기는 것뿐이고, 그 뒤에 무엇이 일어나는지는 지지 않는다 —
읽는 쪽은 모바일 홈의 자동제어 라벨과 최근 이벤트 피드 둘이다.

- 세션에서 매장·회원을 꺼내 엔티티를 세우고, 저장소 포트에 넘긴 뒤 그 결과를 접수증으로 돌린다.
- 맡길 도메인 서비스가 없다. 어휘 검증과 식별자 발급은 `ComfortFeedback.record` 가 진다.
- 트랜잭션은 저장소 포트가 연다(`write_tx` 한 문장). 여기서 여는 경계가 없다.
- **존 귀속은 선택이고, 오면 매장 경계를 여기서 본다.** 앱이 `zone_id` 를 안 보내면 매장
  귀속만 남는다(NULL) — 앱과 lockstep 이 아니라 그 상태가 정상이다. 보냈다면 그 존이 세션의
  매장 것인지 확인하고, 아니면 저장하지 않는다. 그 확인을 여기서 하는 이유는 세션이 여기까지만
  오기 때문이다(DTO 는 세션을 모르고, 엔티티는 다른 행을 조회할 수 없다).
- NOTE **`PAUSE_AUTOMATION` 은 자동제어를 멈추지 않는다.** 제어 경로에 `comfort_feedback` 을
  읽는 자리가 없다 — 이 값은 화면 문구 둘로만 흐른다. 이름이 지키지 않는 약속을 하고 있고,
  자동제어가 돌아오는 날 함께 볼 일이다.
"""

import logging
from datetime import datetime
from typing import Callable
from uuid import UUID

from pydantic import BaseModel

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.domain.models import ComfortFeedback
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.ports.repositories.feedback_repository import FeedbackRepository
from app.core.ports.repositories.zone_repository import ZoneRepository

logger = logging.getLogger(__name__)


class FeedbackReceiptResult(BaseModel):
    """`CreateFeedbackUsecase.execute` 의 반환 — 접수증.

    무엇이 접수됐는지는 안 싣는다. 보낸 쪽이 이미 알고 있고, 화면은 이 응답으로 아무것도
    그리지 않는다 — 필요한 것은 "받았다"는 사실과 되짚을 식별자뿐이다.
    """

    feedback_id: str  # 저장된 행의 uuid7. 문자열이다 — 앱은 이 값을 되짚을 때만 쓴다
    created_at: str  # 저장소가 되읽어 준 시각. UTC 오프셋이 붙은 ISO 8601


class CreateFeedbackUsecase:
    """손님이 누른 쾌적도 피드백 한 건을 접수한다."""

    def __init__(
        self,
        feedback_repository: FeedbackRepository,
        zone_repository: ZoneRepository,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.feedback_repository = feedback_repository
        self.zone_repository = zone_repository
        self.clock = clock

    def execute(
        self,
        session: MobileSession,
        feedback_type: FeedbackType,
        zone_id: UUID | None = None,
    ) -> FeedbackReceiptResult:
        """피드백 한 건을 접수한다.

        1. 존을 보냈다면 그것이 **세션의 매장 것인지** 확인한다. 아니면 400 으로 접고
           아무것도 저장하지 않는다. 안 보냈으면 이 단계를 건너뛴다.
        2. 세션의 매장·회원 식별자로 `ComfortFeedback` 을 세워 저장소 포트에 넘기고,
           저장된 행을 되받는다. 어휘 검증과 uuid7 발급은 그 팩토리가 진다.
        3. 접수 사실을 audit 로그로 남긴다.

        Args:
            session: 모바일 세션. 매장·회원 귀속은 여기 담긴 값으로만 정해진다.
            feedback_type: 업무 어휘. 앱 표기(`"hot"`)를 이 어휘로 세우는 일은 `FeedbackRequest` 가
                이미 했다 — 여기 오는 값은 셋 중 하나임이 보장된다.
            zone_id: 손님이 앉은 공간. **선택이다** — 앱이 자기 존을 고르는 화면이 아직 없어
                (미결 Q3) 안 오는 것이 오늘의 정상이고, 그때 이 귀속은 NULL 로 남는다.
        Returns:
            접수증. `created_at` 은 우리가 읽은 시각이 아니라 **저장소가 되읽어 준 값**이다
            (아래 NOTE).
        Raises:
            AppException: 보낸 존이 이 매장 것이 아니면(없는 존 포함) ZONE_NOT_IN_STORE.
        """
        # NOTE `self.clock()` 이 읽은 값은 `comfort_feedback.created_at` 에 **저장되지 않는다.**
        # 그 컬럼은 DB 시계를 유지한다(30분 창 비교·커서 정렬이 그 값을 쓴다). `record` 가 `now` 를
        # 요구하므로 엔티티를 세우려면 읽어야 할 뿐이고, 저장된 시각은 저장소가 RETURNING 으로
        # 되읽어 준다 — 아래 `feedback.created_at` 이 그것이다.
        store_id = UUID(session.store_id)

        # 1 매장 경계. 저장소가 경계 술어를 함께 걸어 조회하므로, 남의 매장 존과 없는 존이
        #   여기서는 같은 `None` 이다 — 가르지 않는 것이 의도다(가르면 남의 매장 존 id 를
        #   넣어 보는 것만으로 그 id 의 실재 여부가 샌다). 이 확인과 아래 저장 사이는
        #   창이지만, 그 사이에 존이 지워져도 마지막 그물은 FK 가 진다.
        if zone_id is not None and self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)

        # 2 필드를 여기서 만지지 않는다(검증·uuid7 은 `record` 책임). 저장된 시각은
        #   로컬 clock 이 아니라 저장소가 되읽은 값만 진짜다(위 NOTE).
        feedback = self.feedback_repository.create(
            ComfortFeedback.record(
                store_id=store_id,
                member_id=UUID(session.member_id),
                feedback_type=feedback_type,
                now=self.clock(),
                zone_id=zone_id,
            )
        )

        # 3 응답엔 무엇을 접수했는지 안 실린다 — 되짚을 유일한 자리가 이 로그다.
        #   존은 **저장된 값**을 싣는다(안 보냈으면 None) — 요청 값이 아니라 원장에 남은
        #   것이 이 사건의 내용이다.
        logger.info(
            "모바일 피드백 접수",
            extra={
                "_obs": {
                    "event": "mobile_feedback",
                    "log_group": "audit",
                    "payload": {
                        "member_id": str(session.member_id),
                        "store_id": str(session.store_id),
                        "zone_id": str(feedback.zone_id) if feedback.zone_id else None,
                        "feedback_type": feedback_type,
                    },
                }
            },
        )
        return FeedbackReceiptResult(
            feedback_id=str(feedback.id),
            created_at=feedback.created_at.isoformat(),
        )
