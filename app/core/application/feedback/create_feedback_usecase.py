"""application · Usecase — 쾌적도 피드백을 접수하고, 오늘 남은 시간의 설정 온도를 조정한다."""

import logging
from datetime import datetime, time
from typing import Callable, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError
from uuid6 import uuid7

from app.common.clock import to_kst, utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.domain.models import ComfortFeedback
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.services.zone.zone_schedule_feedback_service import ZoneScheduleFeedbackService
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.domain.services.zone.zone_schedule_edit_service import (
    ZoneScheduleEditService,
)
from app.core.ports.repositories.feedback_repository import FeedbackRepository
from app.core.ports.repositories.zone_repository import ZoneRepository
from app.core.ports.repositories.zone_schedule_change_repository import (
    ZoneScheduleChangeRepository,
)
from app.core.ports.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)


def _no_value_reason(kind: ScheduleKind) -> str:
    """락 안에서 `current_c is None` 이 된 이유를 사실대로 말한다(S4).

    옛 문구는 모든 원인을 "꺼져"로 뭉뚱그렸는데, 계획 뒤·락 앞 사이에 누가 그 구간을
    규칙으로 바꾼 경우는 꺼진 것이 아니다 — 규칙 구간은 실온이 조건에 안 걸렸을 뿐
    냉방이 도는 상태일 수도 있다.
    """
    if kind is ScheduleKind.MANUAL:
        return "자동제어를 멈춘 구간이 되어"
    return "규칙 구간이 되어" if kind is ScheduleKind.RULE else "이 구간이 꺼져"


class ScheduleAdjustResult(BaseModel):
    """접수한 피드백이 시간표에 무엇을 했나 — 응답에 함께 실린다.

    NOTE 결과를 알리지 않고 넘어가지 않기 위해 있는 필드다. 냉방이 꺼진 구간에서 누른
    요청은 접수는 되지만 조정할 값이 없는데, 그 사실이 응답에 없으면 화면은 성공만 보고
    아무 설명도 못 한다 — 그것이 1차 파일럿 불만 #4("눌러도 안 올라간다")가 났던 모양이다.

    **거절은 여기 담기지 않는다.** 안전 범위 초과(409)·자동제어를 멈춘 구간(409)·연속 입력
    제한(429)은 응답이 아니라 예외로 나가고, 그 요청은 `comfort_feedback` 에도 아무 행을
    남기지 않는다 —
    `WorkOrderCloseResult.outcome` 이 같은 위치에서 같은 모양을 쓴다(실패 종류를 Literal 에
    적어 두되 오늘 그 값으로 나가는 응답은 없다).
    """

    # 응답 본문의 일부 그 자체다 — 라우터가 이 결과를 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    # APPLIED = 누른 시각부터 그 요일 끝까지(유지 시간이면 그 N분)의 설정 온도가 실제로
    # 바뀌었다. OFF_RUN = 지금이 냉방이 꺼진 구간이라 조정할 값이 없었다(앞선 전환점이 아예
    # 없는 시각도 여기다 — 각 요일은 00:00 에 꺼진 상태로 시작한다). RULE_RUN = 지금이 규칙
    # 구간이다 — 접수는 되지만 **규칙 값은 건드리지 않는다**. 앱 문구는
    # "지금은 규칙이 온도를 맡고 있어요".
    outcome: Literal["APPLIED", "OFF_RUN", "RULE_RUN"]
    zone_id: UUID  # 조정 대상 존. 좌표(요일·시각)는 싣지 않는다 — 그것을 읽는 곳은 이력 조회 API 다
    # 누른 시각부터의 설정 온도. `OFF_RUN`·`RULE_RUN` 이면 None 이고, 그때 화면이 할 말은
    # "지금은 냉방을 안 하는 시간이라 바꿀 값이 없어요"(`OFF_RUN`) 또는 "지금은 규칙이
    # 맡고 있어요"(`RULE_RUN`)다.
    setpoint_c: Optional[int] = None
    # 확장 손잡이 — 이 조정이 남긴 이력 묶음. `OFF_RUN`·`RULE_RUN` 이면 남긴 것이 없어
    # None 이다.
    group_id: Optional[UUID] = None
    # 이 조정이 닫히는 시각(KST 벽시계). 유지 시간이 없으면 마지막으로 민 전환점 다음의
    # 전환 시각이고, 유지 시간이 있으면 그 창의 끝(규칙에서 멈추면 그 규칙 전환점의 시각)이다.
    # 그 요일 끝까지 가면 `None` 이고, `OFF_RUN`·`RULE_RUN` 이면 민 것이 없으니 닫힐 조정도
    # 없어 역시 `None` 이다.
    # 시각이지만 건드린 좌표가 아니다 — 우리가 안 건드린 다음 전환점이 어디서 이 조정을
    # 닫는가라는 요약이라, 위 `zone_id` 줄의 "좌표는 안 싣는다" 와 부딪히지 않는다.
    effective_until: Optional[time] = None
    # 누른 시각과 `effective_until` 사이에 **냉방이 꺼지는**(`kind=OFF`) 전환점이 끼어
    # 있는가. 규칙 전환점(`kind=RULE`)은 여기 안 든다 — 꺼진 것이 아니라서 이 신호를 켜면
    # 화면이 없는 정전을 말한다(그 자리는 `stopped_by_rule` 이 진다). 끼어 있으면 조정이
    # 닿는 시간이 한 덩어리가 아니라 토막이라, 화면이 끝 시각을 말하면 꺼진 토막까지 켜는
    # 것으로 읽힌다(고객 매장 평일 14:30 끄기·16:00 켜기가 그 모양이다). `OFF_RUN`·`RULE_RUN`
    # 이면 민 구간 자체가 없어 거짓이다.
    # 서버는 여기까지만 낸다 — 이 둘로 어떤 문장을 고를지는 화면이 정한다.
    interrupted_by_off_run: bool = False
    # 뒤쪽 전환점을 밀다가 **규칙 전환점**(`kind=RULE`)을 만나 거기서 멈췄는가(정본 문서
    # §2 #4). 규칙 구간에는 규칙만 말하므로(동작 원칙 1) 민 구간이 규칙 전환점을 넘지
    # 않고 거기서 끝난다 — `True` 면 `effective_until` 이 그 규칙 전환점의 시각이다.
    #
    # `interrupted_by_off_run` 과 뜻이 다른 별개 칸이다: 저것은 민 구간 **안에** 낀 꺼진
    # 토막을 말하고(끊겼다가 다시 이어진다), 이것은 민 구간이 **거기서 끝났다는 경계**
    # 자체를 말한다(다시 안 이어진다) — 규칙 구간은 꺼진 것이 아니므로 한 칸에 같이
    # 실으면 화면이 없는 정전을 말하거나(꺼짐 칸에 얹으면), 조정이 안 끊긴 것처럼
    # 보인다(안 실으면 — 이 판의 검수가 실측한 결함이 그 모양이었다). `OFF_RUN`·
    # `RULE_RUN` 이면 민 구간 자체가 없어 거짓이다.
    stopped_by_rule: bool = False


class FeedbackReceiptResult(BaseModel):
    """`CreateFeedbackUsecase.execute` 의 반환값.

    무엇을 접수했는지는 싣지 않는다. 보낸 쪽이 이미 알고 있다. 대신 우리가 그 요청으로
    무엇을 했는지는 싣는다(`schedule`) — 그건 보낸 쪽이 모르는 사실이다.
    """

    feedback_id: str  # 저장된 행의 uuid7. 문자열이다 — 앱은 이 값을 되짚을 때만 쓴다
    created_at: str  # 저장소가 되읽어 준 시각. UTC 오프셋이 붙은 ISO 8601
    # 시간표를 건드린 경로가 아니면 `None` 이다 — `zone_id` 를 안 보낸 누름이 그것이다.
    schedule: Optional[ScheduleAdjustResult] = None


class _AdjustPlan(BaseModel):
    """어느 좌표들을 건드릴 것인가 — 값은 아직 정해지지 않았다.

    조정 후 값을 안 든다. 그 값은 락이 잡은 진짜 값에서 ±1℃ 해야 나오고, 그 자리는 저장소
    콜백 안이다(`_apply_adjust` 본문의 `press`·`follow`) — 여기서 미리 계산해 두면 그 절대값이
    락 안의 진짜 값을 덮어, 그 사이에 저장된 운영자의 편집이 이력에만 남고 시간표에서는
    사라진다.

    이것이 서 있다는 사실이 말하는 것은 *"누른 시각이 냉방을 하는 구간이다"* 하나다 — 통과
    여부는 락 뒤에서 한 번 더 묻는다.
    """

    model_config = ConfigDict(frozen=True)

    store_id: UUID  # 매장 소속. 쓰기 슬롯이 이 값으로 `zones` 조인 조건을 건다
    zone_id: UUID  # 조정 대상 존. 호출자가 정한 값이지 읽어 온 엔티티가 든 값이 아니다(포트 docstring)
    iso_weekday: int  # 누른 시각의 요일(KST). 1=월 … 7=일
    at: time  # 누른 시각(KST). 여기에 전환점이 선다
    # 누른 좌표에 이미 서 있는 전환점. `None` 이면 새로 세운다 — 좌표가 PK 라 있는 자리에
    # 또 세우면 저장소가 `ValueError` 를 낸다. **값은 락 안에서 다시 읽으므로** 여기 실린
    # `setpoint_c` 는 "그때 그랬다" 는 기록일 뿐 조정의 재료가 아니다.
    pressed: Optional[ZoneSchedule] = None
    # 같은 요일에서 누른 시각 뒤에 오는 전환점들, 시각 오름차순. **설정 온도 전환점만
    # 든다** — 끄기·규칙(S4)은 둘 다 빠져 있다. 밀 값이 없거나(끄기), 사람이 밀 수 있는
    # 값이 아니다(규칙, 동작 원칙 1). 좌표만 쓴다(값은 락 안에서 다시 본다).
    #
    # ⚠️ **규칙 전환점을 만나면 그 앞까지만 든다.** 끄기는 건너뛰고 계속 찾지만(밀 값이
    # 없는 토막일 뿐 조정이 끝나는 경계가 아니다), 규칙은 다르다 — 규칙 구간에는 규칙만
    # 말하므로(동작 원칙 1) 그 뒤 전환점은 이 누름이 닿을 수 없는 영역이다. 옛 구현은
    # `kind is SETPOINT` 로만 걸러 규칙 전환점을 건너뛰고 그 뒤의 설정 온도까지 밀었다 —
    # 규칙 구간을 조정한 적이 없다는 접수증(§2 #4)이 실제로는 그 구간을 덮어쓰고 있었다.
    later: list[ZoneSchedule] = []
    # 아래 셋은 건드릴 좌표가 아니라 그 조정이 어디까지 닿는가이고, 접수증이 그대로
    # 싣는다(`ScheduleAdjustResult` 의 같은 이름 세 필드). 여기 함께 실리는 것은 재료가 같아서다
    # — 끄기·규칙까지 든 "그 시각 뒤 전환점 전부" 를 `_plan_adjust` 가 한 번 읽어 넷을 다 낸다.
    effective_until: Optional[time] = None
    interrupted_by_off_run: bool = False
    # 규칙 전환점을 만나 거기서 멈췄는가. `True` 면 `effective_until` 이 그 규칙 전환점의
    # 시각이다(`ScheduleAdjustResult.stopped_by_rule` 과 같은 뜻).
    stopped_by_rule: bool = False
    # 유지 시간 창의 끝에 원래 값으로 돌아오는 전환점을 세울 시각. `None` 이면 세우지 않는다
    # — 유지 시간이 없거나, 창 끝에 이미 전환점이 있거나, 규칙에서 멈췄거나, 원래 꺼져 있었다.
    # 좌표만 든다: 복귀 값은 락 안에서, 어떤 편집보다 먼저 읽어야 조정 전 값이다.
    restore_at: Optional[time] = None


class CreateFeedbackUsecase:
    """쾌적도 피드백을 접수하고, 누른 시각부터 그 요일 끝까지(유지 시간이면 그 N분)의 설정
    온도를 1도 조정한다."""

    def __init__(
        self,
        feedback_repository: FeedbackRepository,
        zone_repository: ZoneRepository,
        zone_schedule_change_repository: ZoneScheduleChangeRepository,
        zone_schedule_service: ZoneScheduleService,
        zone_schedule_feedback_service: ZoneScheduleFeedbackService,
        zone_schedule_edit_service: ZoneScheduleEditService,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.feedback_repository = feedback_repository
        self.zone_repository = zone_repository
        self.zone_schedule_change_repository = zone_schedule_change_repository
        self.zone_schedule_service = zone_schedule_service
        self.zone_schedule_feedback_service = zone_schedule_feedback_service
        self.zone_schedule_edit_service = zone_schedule_edit_service
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(
        self,
        session: MobileSession,
        feedback_type: FeedbackType,
        zone_id: UUID | None = None,
        hold_minutes: int | None = None,
    ) -> FeedbackReceiptResult:
        """피드백을 접수한다. `zone_id` 와 함께 오면 오늘 남은 시간의 설정 온도도 조정한다.

        조정 대상은 누른 시각에 세우는 전환점과 그 요일에서 그 뒤에 오는 전환점 전부이고,
        냉방이 꺼진 구간이면 접수만 하고 조정은 건너뛴다. 거절(안전 범위 초과·연속 입력
        제한)은 존 락 안에서 나고, 그 요청은 경계가 통째로 되감기므로 어느 표에도 행이 남지
        않는다 — 좌표 하나가 막으면 전부 거절이다. 자동제어를 멈춘 구간의 누름은 조정
        대상을 고르는 단계(2)에서 거절한다 — 아직 아무것도 안 쓴 자리라 남는 행이 없다.

        단계별 상세는 본문의 번호 주석에 있다.

        Args:
            session: 모바일 세션. 매장·회원 소속은 여기 담긴 값으로만 정해진다.
            feedback_type: 피드백 종류. 앱 표기(`"down"`)를 이 값으로 바꾸는 일은
                `FeedbackRequest` 가 이미 했다 — 여기 오는 값은 둘 중 하나임이 보장된다.
            zone_id: 손님이 저장된 공간. 선택이다 — 앱이 자기 존을 고르는 화면이 아직 없어
                (미결 Q3) 안 오는 것이 오늘의 정상이고, 그때 이 소속은 NULL 로 남고 시간표도
                조정되지 않는다.
            hold_minutes: 유지 시간(분). 오면 누른 시각부터 그 N분만 조정하고 끝에서 원래
                값으로 돌아온다. 안 오면 그 요일 끝까지 조정한다.
        Returns:
            접수 결과. `created_at` 은 우리가 읽은 시각이 아니라 저장소가 되읽어 준 값이다
            (아래 NOTE). `schedule` 은 시간표를 건드린 경로일 때만 채워진다.
        Raises:
            AppException: 보낸 존이 이 매장 것이 아니면(없는 존 포함) ZONE_NOT_IN_STORE,
                건드릴 좌표 하나라도 조정 후 값이 안전 범위 밖이면
                ZONE_SCHEDULE_LIMIT_REACHED(409) — 그 좌표가 detail 에 실린다 —,
                지금이 자동제어를 멈춘 구간이면 ZONE_SCHEDULE_MANUAL_RUN(409),
                직전 조정 뒤로 덜 기다렸으면 ZONE_SCHEDULE_COOLDOWN(429), 누른 좌표가 고르는
                사이에 차 버렸으면 ZONE_SCHEDULE_DUPLICATE(400), 유지 시간이 한도 밖이면
                ZONE_SCHEDULE_INVALID(400).
        """
        # 이 시각은 엔티티를 세우는 재료일 뿐이다 — 저장되는 `created_at` 은 DB 시계이고
        # 저장소가 되읽어 준다.
        now = self.clock()
        store_id = UUID(session.store_id)
        member_id = UUID(session.member_id)

        # 0 유지 시간 한도. 구간 종류·존 유무와 무관한 규칙이라 무엇보다 먼저 잰다 — 창을
        #   계산하는 설정 온도 구간에서만 재면 꺼진 구간·규칙 구간·존 없는 누름이 한도 밖 값을
        #   그대로 접수하고 감사 로그에 남긴다.
        if hold_minutes is not None:
            try:
                self.zone_schedule_feedback_service.ensure_hold_minutes(hold_minutes)
            except ValueError as error:
                raise AppException(ZoneErrorCode.ZONE_SCHEDULE_INVALID, detail=str(error)) from error

        # 1 매장 소속 확인. 남의 매장 존과 없는 존을 같은 `None` 으로 접는다 — 가르면 실재 여부가 샌다.
        if zone_id is not None and self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)

        # 2 조정 대상을 고른다(읽기만). 꺼진 구간·규칙 구간이면 그 사실을 나타내는 문자열이고,
        #   그것은 거절이 아니라 접수증에 실린다(`_AdjustPlan` 이 서는 것은 설정 온도
        #   구간뿐이다). 자동제어를 멈춘 구간이면 여기서 거절이 난다 — 3 의 저장에 닿기 전이다.
        plan_outcome = (
            self._plan_adjust(store_id=store_id, zone_id=zone_id, now=now, hold_minutes=hold_minutes)
            if zone_id is not None
            else None
        )
        plan = plan_outcome if isinstance(plan_outcome, _AdjustPlan) else None

        # 3 `comfort_feedback`·시간표·이력을 한 경계 안에서 저장한다. 거절도 이 안에서 나고 되감긴다.
        group_id = uuid7() if plan is not None else None
        saved: list[ZoneSchedule] | None = None
        with self.unit_of_work:
            feedback = self.feedback_repository.create(
                ComfortFeedback.record(
                    store_id=store_id,
                    member_id=member_id,
                    feedback_type=feedback_type,
                    now=now,
                    zone_id=zone_id,
                )
            )
            if plan is not None and group_id is not None:
                saved = self._apply_adjust(
                    plan, feedback_type=feedback_type, member_id=member_id, group_id=group_id, now=now
                )

        adjust = self._receipt_adjust(
            zone_id=zone_id, plan_outcome=plan_outcome, saved=saved, group_id=group_id
        )

        # 4 응답은 접수 내용을 안 싣는다 — 조정하지 못한 이유가 남는 유일한 곳이 이 로그다.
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
                        "hold_minutes": hold_minutes,
                        "schedule_outcome": adjust.outcome if adjust is not None else None,
                        "schedule_group_id": str(group_id) if group_id is not None else None,
                        # 한 번 누름이 좌표 여럿을 민다 — 몇 개였는지는 이 줄에만 남는다
                        # (어느 좌표였는지는 그 묶음으로 이력 표에서 읽는다).
                        "schedule_switch_count": len(saved) if saved is not None else None,
                    },
                }
            },
        )
        return FeedbackReceiptResult(
            feedback_id=str(feedback.id),
            created_at=feedback.created_at.isoformat(),
            schedule=adjust,
        )

    def _plan_adjust(
        self, *, store_id: UUID, zone_id: UUID, now: datetime, hold_minutes: int | None = None
    ) -> "_AdjustPlan | Literal['OFF_RUN', 'RULE_RUN']":
        """조정할 좌표들을 고른다. 아무것도 저장하지 않는다.

        조정 대상 경로임은 호출자가 이미 확인했다 — `zone_id` 가 실려 왔다. 여기서 다시
        확인하지 않는 것은 그 판정이 응답의 `schedule` 필드도 함께 결정하기 때문이다
        (두 벌이면 서로 어긋난다).

        `_AdjustPlan` 이 아닌 문자열은 "거절이 아니라 조정할 값이 없다" 는 뜻이다 —
        `OFF_RUN`(냉방이 꺼진 구간) 또는 `RULE_RUN`(규칙이 맡은 구간, S4). 둘 다 그
        판정이 먼저다: 안 하면 영업이 끝난 시각의 누름이 꺼져 있어야 할 시간에 전환점을
        세우거나, 규칙 구간의 값을 건드리게 된다(9/18 회의 결정 — 피드백은 규칙 값을
        안 바꾼다).

        값은 여기서 안 정한다. 조정 폭도 연속 입력 제한도 존 락 뒤라야 뜻이 서고, 그
        자리는 쓰기 슬롯의 콜백이다(모듈 docstring). 여기 남는 것은 *"어느 좌표를 세우고 어느
        좌표를 미는가"*, 그리고 그 조정이 어디까지 닿는가 둘이다 — 어느 쪽도 값이 아니라
        좌표의 일이고, 그 좌표는 벽시계가 정하지 남의 저장이 정하지 않는다.

        유지 시간이 오면 창 계산을 `plan_hold` 에 맡긴다. 창이 그 요일 끝을 넘으면 그것이 곧
        "그날 끝까지" 라 아래 유지 시간 없는 계산을 그대로 탄다. 그 한도는 `execute` 가
        이미 쟀다.

        Raises:
            AppException: 누른 시각이 자동제어를 멈춘 구간이면 ZONE_SCHEDULE_MANUAL_RUN.
                여기서 나는 거절은 이것 하나다 — 값을 봐야 아는 나머지 거절은 존 락 뒤에서 난다.
        """
        # 시간표 좌표(요일·시각)는 매장 벽시계(KST) 다 — `now`(UTC)를 그대로 쓰면 어긋난다.
        local = to_kst(now)
        iso_weekday = local.isoweekday()
        # 분까지만 남긴다 — 벽시계는 마이크로초를 들고 오는데 시간표 좌표는 점주가 화면에서
        # 세우는 것과 같은 눈금이라야 한다. 안 자르면 누를 때마다 새 좌표가 되어 아래
        # `pressed` 가 영영 `None` 이고, 편집 화면에 `14:23:45.311140` 짜리 전환점이 선다.
        at = local.time().replace(second=0, microsecond=0)

        run = self.zone_schedule_service.run_of(
            store_id=store_id, zone_id=zone_id, iso_weekday=iso_weekday, at=at
        )
        if run is None or run.kind is ScheduleKind.OFF:
            # 냉방이 꺼진 구간. 접수는 그대로 진행하고, 그 사실이 응답에 실린다.
            return "OFF_RUN"
        if run.kind is ScheduleKind.RULE:
            # 규칙이 맡은 구간(S4). 접수만 하고 규칙 값은 안 건드린다.
            return "RULE_RUN"
        if run.kind is ScheduleKind.MANUAL:
            # 자동제어를 멈춘 구간. 접수도 하지 않고 거절한다 — 이 구간에는 서버가 아무것도
            # 쏘지 않아 누른 것이 닿을 곳이 없다. 저장 경계를 열기 전이라 남는 행이 없다.
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_MANUAL_RUN)
        # 여기 왔으면 `run.kind is SETPOINT` 이고 `run.setpoint_c` 가 있다(불변식).
        remaining = self.zone_schedule_service.switches_after(
            store_id=store_id, zone_id=zone_id, iso_weekday=iso_weekday, at=at
        )
        if hold_minutes is not None:
            window = self.zone_schedule_feedback_service.plan_hold(
                at=at, hold_minutes=hold_minutes, switches_after=remaining
            )
            if window is not None:
                return _AdjustPlan(
                    store_id=store_id,
                    zone_id=zone_id,
                    iso_weekday=iso_weekday,
                    at=at,
                    pressed=run if run.at == at else None,
                    later=window.later,
                    effective_until=window.effective_until,
                    interrupted_by_off_run=window.interrupted_by_off_run,
                    stopped_by_rule=window.stopped_by_rule,
                    restore_at=window.restore_at,
                )
        # 자동제어를 멈춘 전환점을 만나면 거기서 멈춘다 — 그 구간에는 아무것도 쏘지 않으므로
        # 그 뒤는 이 누름이 닿지 않는다. 그 전환점까지만 남겨 두면 아래 계산이 그것을 조정이
        # 닫히는 자리(`effective_until`)로 읽는다. 규칙과 달리 `stopped_by_rule` 은 거짓이다.
        manual_switch = next((switch for switch in remaining if switch.kind is ScheduleKind.MANUAL), None)
        if manual_switch is not None:
            remaining = [switch for switch in remaining if switch.at <= manual_switch.at]
        # 규칙 전환점을 만나면 **거기서 멈춘다**(정본 문서 §2 #4) — 규칙 구간에는 규칙만
        # 말하므로(동작 원칙 1) 그 뒤는 이 누름이 손댈 수 없는 영역이다. `remaining` 은
        # 시각 오름차순이므로 첫 규칙 전환점이 곧 그 경계다.
        rule_switch = next((switch for switch in remaining if switch.kind is ScheduleKind.RULE), None)
        # 규칙 경계 **앞**만 후보로 둔다. 끄기는 여기서도 안 거른다 — 끄기는 밀 값이 없는
        # 토막일 뿐 조정이 끝나는 경계가 아니라서, 그 뒤에도 계속 설정 온도를 찾는다(옛
        # 동작 그대로).
        pushable = [switch for switch in remaining if rule_switch is None or switch.at < rule_switch.at]
        # 설정 온도 전환점만 민다 — 끄기는 뺀다(밀 값이 없다).
        later = [switch for switch in pushable if switch.kind is ScheduleKind.SETPOINT]
        # 조정이 닿는 끝은 마지막으로 미는 전환점 다음이다. 밀 것이 하나도 없으면 누른
        # 시각 자체가 마지막이고, 그 뒤가 아예 없으면 조정은 그 요일 끝까지 간다(`None`).
        last_at = later[-1].at if later else at
        if rule_switch is not None:
            # 규칙 전환점 자체가 끝이다 — 그 뒤에 설정 온도가 더 있어도 안 본다.
            effective_until = rule_switch.at
        else:
            beyond = [switch for switch in remaining if switch.at > last_at]
            effective_until = beyond[0].at if beyond else None
        return _AdjustPlan(
            store_id=store_id,
            zone_id=zone_id,
            iso_weekday=iso_weekday,
            at=at,
            # 누른 시각에 전환점이 이미 서 있으면 그것을 고친다 — 같은 좌표에 또 세우면 PK 가
            # 막는다. `run_of` 가 같은 시각을 포함하므로 그 답이 곧 이 판정이다.
            pressed=run if run.at == at else None,
            later=later,
            effective_until=effective_until,
            # **꺼짐 전환점만** 센다 — 규칙 전환점(S4)은 안 든다(그 자리는 `stopped_by_rule`
            # 이 진다). 규칙 경계 앞(`pushable`)만 보는 것은 그 뒤의 꺼짐은 애초에 이
            # 조정과 무관해서다.
            #
            # 기준은 `last_at`(마지막으로 **민** 설정 온도 전환점)이 아니라 `effective_until`
            # (접수증이 말하는 유효 구간의 끝, 규칙 경계 포함)이다 — 밀 설정 온도가 하나도
            # 없어 `last_at` 이 누른 시각 자체로 고정돼도, 그 뒤 규칙 경계 앞까지는 여전히
            # "지금부터 effective_until 까지 유효" 라고 접수증이 말하므로 그 구간 안의 꺼짐은
            # 반드시 잡혀야 한다. `last_at` 기준이면 그 사이의 꺼짐이 통째로 감춰진다(S5 검수
            # 1번 — 07:00 SETPOINT·12:00 누름·14:30 OFF·16:00 RULE·20:00 SETPOINT 배치가 실측).
            interrupted_by_off_run=any(
                switch.kind is ScheduleKind.OFF and (effective_until is None or switch.at < effective_until)
                for switch in pushable
            ),
            stopped_by_rule=rule_switch is not None,
        )

    def _apply_adjust(
        self,
        plan: _AdjustPlan,
        *,
        feedback_type: FeedbackType,
        member_id: UUID,
        group_id: UUID,
        now: datetime,
    ) -> list[ZoneSchedule]:
        """누른 좌표를 세우거나 고치고, 그 뒤 전환점들을 민다. 트랜잭션 안에서만 부른다.

        건드리는 것은 누른 좌표 하나와 그 요일에 남은 전환점 전부다. 좌표마다 시간표와
        이력이 한 덩어리로 저장되는 것은 도메인 서비스가 지고(`ZoneScheduleEditService`),
        그 편집들이 서로에게도 한 덩어리인 것은 이 메서드를 감싼 창구의 경계가 진다.

        값을 정하는 콜백 둘이 이 본문 안에 산다. 쓰기 슬롯이 존 락을 잡은 뒤에 부르는
        자리라, 밖으로 빼면 조정의 재료가 어디서 오는지를 읽는 사람이 파일을 뒤져야 한다.

        누른 좌표가 먼저다. 존 락은 첫 쓰기의 첫 단계가 잡고 커밋까지 쥐므로, 연속 입력
        제한이 그 콜백에서 한 번 돌면 뒤엣것들은 이미 같은 락 안이다.

        묶음(`group_id`)은 하나다: 확장이 이 묶음으로 조정 전 값을 도로 찾고, 추적 화면이
        한 번 누름을 한 줄기로 그린다.

        유지 시간 창이면 민 뒤에 창 끝(`restore_at`)에 복귀 전환점을 세운다. 그 값은 `press`
        가 락 안에서, 어떤 편집보다 먼저 읽어 둔 것이다 — 밀고 나서 읽으면 이미 한 걸음 옮긴
        값을 읽는다. 락 안에서 보니 그 시각이 꺼짐·규칙이 됐으면 돌아올 값이 없어, 그 시각에
        이미 전환점이 섰으면 그것이 곧 복귀라 안 세운다 — 어느 쪽이든 나머지는 그대로 저장한다.

        Returns:
            저장된 전환점들 — 저장소가 되읽어 준 것이고 첫 칸이 누른 좌표다. 응답의 설정
            온도가 이 값이라야 화면이 보는 값과 표에 남은 값이 갈리지 않는다.

        Raises:
            AppException: 1단계와 여기 사이에 존이나 그 전환점이 사라졌으면 ZONE_NOT_IN_STORE,
                누른 좌표가 그 사이에 차 버렸으면 ZONE_SCHEDULE_DUPLICATE, 직전 조정 뒤로 덜
                기다렸으면 ZONE_SCHEDULE_COOLDOWN, 그 사이에 누른 구간이 자동제어 중지가 됐으면
                ZONE_SCHEDULE_MANUAL_RUN, 조정할 값이 없거나 조정 후 값이 안전 범위
                밖이면 ZONE_SCHEDULE_LIMIT_REACHED — 어느 쪽이든 트랜잭션이 롤백하므로
                `comfort_feedback` 에 남는 것도 없다.
        """

        def _stepped(schedule: ZoneSchedule, current_c: int, *, coordinate_label: str) -> ZoneSchedule:
            """`current_c` 에서 한 걸음 옮긴 **새 인스턴스**를 만든다 — 좌표·메모는 그대로.

            S3 — `ZoneSchedule` 이 `frozen=True` 라(그 모듈 docstring) `schedule.setpoint_c
            = ...` 같은 제자리 대입이 없다. `kind`·`rule` 은 명시로 `SETPOINT`·`None` 을
            싣는다 — `press`·`follow` 는 `current_c` 가 있어야만(위 가드) 불리므로, 그
            시각을 지배하던 전환점은 이미 `SETPOINT` 였다(규칙 구간은 `setpoint_c` 가
            `None` 이라 이 가드에 먼저 걸린다 — RULE 구간 피드백은 S4 가 다룬다).
            """
            try:
                new_c = self.zone_schedule_feedback_service.adjusted_setpoint(current_c, feedback_type)
                return ZoneSchedule(
                    zone_id=schedule.zone_id,
                    iso_weekday=schedule.iso_weekday,
                    at=schedule.at,
                    kind=ScheduleKind.SETPOINT,
                    setpoint_c=new_c,
                    rule=None,
                    memo=schedule.memo,
                )
            except ValidationError as error:
                raise AppException(
                    ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED,
                    detail=f"{coordinate_label}: {error}",
                ) from error

        # 복귀 값 — `press` 가 채운다. 설정 온도가 아니거나(꺼짐·규칙) 그 시각에 이미 전환점이
        # 있으면 `None` 으로 남는다.
        restore_c: list[int | None] = [None]

        def press(schedule: ZoneSchedule) -> tuple[ZoneSchedule, int | None]:
            """누른 좌표 — 존 락 안이다. 연속 입력 제한을 재고 한 걸음 옮긴다.

            제한은 **여기서 한 번만** 잰다. 뒤 좌표에서 또 재면 이 트랜잭션이 방금 남긴 이력을
            자기가 읽어 제 누름을 연타로 거절한다. 락 앞에서 재도 안 된다 — 같은 존을 거의
            동시에 누른 둘이 둘 다 빈 이력을 읽고 통과한다(락은 쓰기만 줄 세운다).

            **제한이 세는 것은 사장님이 누른 계열의 조정뿐이다** — 저장소가 그 시각 하나를
            골라 낸다(`find_last_feedback_adjusted_at`). 운영자·점주가 편집 창구로 고친 것은
            안 센다: 사장님이 누른 적이 없으니 기다릴 근거도 없다. 묶음을 받아 여기서 거르지
            않는 것은 마지막 묶음이 운영자 것이면 그 앞의 피드백이 그 목록에 아예 없어서다.

            재료는 잠근 엔티티가 아니라 `run_of` 가 낸 값이다 — 세우는 갈래에서 그 값은 누른
            시각을 지배하는 앞선 전환점에 있고, 그 행은 이 요청이 잠그지 않는다.

            Returns:
                `(새 인스턴스, 조정 전 설정 온도)`. 세우는 갈래(`ZoneScheduleEditService.create`)
                에서 뒤엣것이 이력의 `before_c` 가 되고, 확장이 *"같은 온도이던 다른 시간대"* 를
                고를 때 쓰는 기준이 그것이다. 고치는 갈래(`update`)는 새 인스턴스만 쓴다
                (`lambda s: press(s)[0]`) — 그쪽 `before_c` 는 `capture_then_mutate` 가 이미
                잠근 옛 엔티티에서 낚아챈다.
            """
            last_adjusted_at = self.zone_schedule_change_repository.find_last_feedback_adjusted_at(
                zone_id=plan.zone_id
            )
            try:
                self.zone_schedule_feedback_service.ensure_cooldown_passed(last_adjusted_at, now)
            except ValueError as error:
                raise AppException(ZoneErrorCode.ZONE_SCHEDULE_COOLDOWN, detail=str(error)) from error
            if plan.restore_at is not None:
                # 이 요청의 첫 쓰기 콜백이라 시간표가 아직 하나도 안 바뀌었다 — 여기서 읽어야 조정 전 값이다.
                governing = self.zone_schedule_service.run_of(
                    store_id=plan.store_id,
                    zone_id=plan.zone_id,
                    iso_weekday=plan.iso_weekday,
                    at=plan.restore_at,
                )
                # 고른 뒤 그 시각에 전환점이 섰으면 그것이 곧 복귀라 새로 안 세운다. 존 락이
                # 커밋까지 쥐어지므로 여기서 비어 있던 좌표는 3단계까지 비어 있다 — 세우다
                # 실패하게 두면 누름 전체가 되감긴다.
                if governing is not None and governing.at != plan.restore_at:
                    restore_c[0] = governing.setpoint_c
            run = self.zone_schedule_service.run_of(
                store_id=plan.store_id, zone_id=plan.zone_id, iso_weekday=plan.iso_weekday, at=plan.at
            )
            if run is not None and run.kind is ScheduleKind.MANUAL:
                # 고른 뒤 락을 잡는 사이에 이 구간이 자동제어 중지가 됐다 — 락 밖에서 본 것과
                # 같은 코드로 거절한다. 경계가 되감아 `comfort_feedback` 도 안 남는다.
                raise AppException(ZoneErrorCode.ZONE_SCHEDULE_MANUAL_RUN)
            current_c = run.setpoint_c if run is not None else None
            if current_c is None:
                raise AppException(
                    ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED,
                    detail=(
                        f"{plan.iso_weekday}요일 {plan.at}: 그 사이에 "
                        f"{_no_value_reason(run.kind if run is not None else ScheduleKind.OFF)} "
                        "조정할 값이 없습니다"
                    ),
                )
            replacement = _stepped(schedule, current_c, coordinate_label=f"{plan.iso_weekday}요일 {plan.at}")
            return replacement, current_c

        def follow(schedule: ZoneSchedule) -> ZoneSchedule:
            """뒤따르는 전환점 — 존 락 안이다. 잠근 제 값에서 같은 폭으로 한 걸음 옮긴다.

            재료가 계획할 때 읽은 값이면 그 사이의 편집을 절대값으로 덮는다. 고르고 난 뒤에
            누가 이 구간을 껐으면 조정할 값이 없다.

            거절 메시지에 어느 좌표가 막았는지를 싣는다 — 전환점 하나가 안전 범위에 걸리면
            그 누름은 통째로 거절되므로(경계가 되감는다), 말하지 않으면 사장님은 30℃ 인 칸 하나
            때문에 막힌 것을 알 길이 없다. 범위 숫자 자체는 안 싣는다(정본은 `ZoneSchedule`).
            """
            current_c = schedule.setpoint_c
            if current_c is None:
                raise AppException(
                    ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED,
                    detail=(
                        f"{schedule.iso_weekday}요일 {schedule.at}: 그 사이에 "
                        f"{_no_value_reason(schedule.kind)} 조정할 값이 없습니다"
                    ),
                )
            return _stepped(schedule, current_c, coordinate_label=f"{schedule.iso_weekday}요일 {schedule.at}")

        def restore(schedule: ZoneSchedule) -> tuple[ZoneSchedule, int | None]:
            """복귀 전환점 — 존 락 안이다. 값은 이미 실려 있고, 이력의 조정 전 값은 지금 그
            시각을 지배하는(방금 민) 값이다."""
            run = self.zone_schedule_service.run_of(
                store_id=plan.store_id, zone_id=plan.zone_id, iso_weekday=schedule.iso_weekday, at=schedule.at
            )
            return schedule, run.setpoint_c if run is not None else None

        # 1 누른 좌표 — 비어 있으면 세우고, 이미 있으면 고친다. 두 갈래가 같은 콜백을 먹는다:
        #   재료가 "락 안에서 본 지금 설정값" 하나라, 갈래마다 다르면 같은 누름이 좌표에 따라
        #   다른 폭으로 움직인다. 세울 값도 이력에 실을 조정 전 값도 콜백이 락 안에서 정한다.
        if plan.pressed is not None:
            pressed = self.zone_schedule_edit_service.update(
                store_id=plan.store_id,
                zone_id=plan.zone_id,
                iso_weekday=plan.iso_weekday,
                at=plan.at,
                # `update` 는 새 인스턴스 하나만 받는다(S3) — `press` 의 `(새 인스턴스,
                # before_c)` 짝 중 뒤엣것은 여기서 안 쓴다. 이력의 `before_c` 는
                # `capture_then_mutate` 가 콜백 앞에서 이미 잠근 옛 엔티티를 낚아채 낸다.
                mutate=lambda schedule: press(schedule)[0],
                group_id=group_id,
                cause=ScheduleChangeCause.FEEDBACK,
                actor_member_id=member_id,
                now=now,
            )
        else:
            try:
                pressed = self.zone_schedule_edit_service.create(
                    store_id=plan.store_id,
                    zone_id=plan.zone_id,
                    schedule=ZoneSchedule(zone_id=plan.zone_id, iso_weekday=plan.iso_weekday, at=plan.at),
                    mutate=press,
                    group_id=group_id,
                    cause=ScheduleChangeCause.FEEDBACK,
                    actor_member_id=member_id,
                    now=now,
                )
            except ValueError as error:
                # 고르는 것과 세우는 것 사이에 남이 그 좌표를 차지했다. 편집 창구와 같은 어휘로 접는다.
                raise AppException(ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE, detail=str(error)) from error
        if pressed is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)

        # 2 그 뒤에 오는 전환점들을 같은 폭으로 민다. 하나라도 사라졌으면 전부 거절이다.
        saved = [pressed]
        for target in plan.later:
            moved = self.zone_schedule_edit_service.update(
                store_id=plan.store_id,
                zone_id=plan.zone_id,
                iso_weekday=target.iso_weekday,
                at=target.at,
                mutate=follow,
                group_id=group_id,
                cause=ScheduleChangeCause.FEEDBACK,
                actor_member_id=member_id,
                now=now,
            )
            if moved is None:
                raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)
            saved.append(moved)

        # 3 유지 시간 창이면 끝에 원래 값으로 돌아오는 전환점을 세운다. 값은 이미 시간표에
        #   서 있던 설정 온도라 범위 검증에 걸릴 일이 없고, 아래 `except` 는 좌표 충돌만 받는다.
        if plan.restore_at is not None and restore_c[0] is not None:
            restore_schedule = ZoneSchedule.of_value(
                zone_id=plan.zone_id,
                iso_weekday=plan.iso_weekday,
                at=plan.restore_at,
                setpoint_c=restore_c[0],
            )
            try:
                restored = self.zone_schedule_edit_service.create(
                    store_id=plan.store_id,
                    zone_id=plan.zone_id,
                    schedule=restore_schedule,
                    mutate=restore,
                    group_id=group_id,
                    cause=ScheduleChangeCause.FEEDBACK,
                    actor_member_id=member_id,
                    now=now,
                )
            except ValueError as error:
                raise AppException(ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE, detail=str(error)) from error
            if restored is None:
                raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)
            saved.append(restored)
        return saved

    @staticmethod
    def _receipt_adjust(
        *,
        zone_id: UUID | None,
        plan_outcome: "_AdjustPlan | Literal['OFF_RUN', 'RULE_RUN'] | None",
        saved: list[ZoneSchedule] | None,
        group_id: UUID | None,
    ) -> ScheduleAdjustResult | None:
        """응답에 실을 조정 결과. 시간표를 건드릴 경로가 아니었으면 `None` 이다.

        설정 온도는 저장된 전환점에서 읽는다 — 우리가 계산한 값이 아니다. 조정이 락 안의
        값 위에서 이뤄지므로 그 둘은 갈릴 수 있고, 그때 화면이 배우는 것은 표에 남은 쪽이어야
        한다. 여럿을 저장했어도 화면이 말할 값은 누른 좌표의 것이라 첫 칸을 읽는다 —
        뒤엣것들은 같은 폭으로 밀렸을 뿐 서로 값이 다르다.

        조정이 닿는 끝은 계획에서 읽는다. 그것은 값이 아니라 좌표가 정하는 사실이고,
        좌표는 락 안에서 안 움직인다 — 쓰기 슬롯은 받은 좌표의 행을 제자리에서 고칠 뿐이다.

        `plan_outcome` 이 `_AdjustPlan` 이 아니면(`"OFF_RUN"`·`"RULE_RUN"` 문자열이거나
        `None`) 그 값이 곧 `outcome` 이다 — `zone_id` 가 없었으면 애초에 이 메서드가
        `None` 을 낸다(위 가드), 그 경우를 뺀 `None` 은 안 온다(호출자가 `zone_id is not
        None` 일 때만 `_plan_adjust` 를 불러 문자열이나 계획을 채운다).
        """
        if zone_id is None:
            return None
        if isinstance(plan_outcome, _AdjustPlan) and saved:
            plan = plan_outcome
        else:
            reason = plan_outcome if isinstance(plan_outcome, str) else "OFF_RUN"
            return ScheduleAdjustResult(outcome=reason, zone_id=zone_id)
        return ScheduleAdjustResult(
            outcome="APPLIED",
            zone_id=zone_id,
            setpoint_c=saved[0].setpoint_c,
            group_id=group_id,
            effective_until=plan.effective_until,
            interrupted_by_off_run=plan.interrupted_by_off_run,
            stopped_by_rule=plan.stopped_by_rule,
        )
