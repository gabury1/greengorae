"""application · Usecase — 쾌적도 피드백을 접수하고, 오늘 남은 시간의 설정 온도를 조정한다.

앱의 「1도 내리기 / 1도 올리기」가 여기로 온다. `comfort_feedback` 에 한 행을 남기고,
`zone_id` 가 함께 오면 **누른 시각에 전환점을 세우고 그 요일에서 그 뒤에 오는 전환점을
전부 같은 폭으로 민다.** 전환점 하나는 다음 전환점까지만 지배하므로, 누른 자리 하나만
고치면 조정이 거기서 끊긴다.

- 밟는 순서: 존 소속 확인 → 조정 대상 고르기(읽기) → 한 경계 안에서 저장 → 감사.
- 값 규칙은 남이 진다 — 조정 폭과 방향은 `FeedbackAdjustService`, 안전 범위는
  `ZoneSchedule`, 연속 입력 제한은 `FeedbackGuardService`, 지금 구간과 그 뒤에 남은
  전환점을 찾는 것은 `ZoneScheduleService` 다. 이 파일은 그들이 낸 실패를 채널 어휘로
  옮기고 호출 순서를 정한다.
- **`comfort_feedback`·시간표·이력이 한 트랜잭션이다.** 전환점 N+1 개를 건드려도 전부
  아니면 전무이고, 그 전부가 한 묶음(`group_id`)이다. 거절된 누름은 아무 행도 안 남긴다.
- ⚠️ **꺼진 구간에서 누르면 전환점을 안 찍는다.** 그 판정이 제일 먼저다 — 안 하면 영업이
  끝난 시각의 누름이 꺼져 있어야 할 시간에 에어컨을 켠다. 그때는 접수만 하고 `OFF_RUN` 이다.
- ⚠️ **무엇을 얼마로 바꿀지는 존 락 뒤에서 정한다.** 어느 좌표를 건드릴지는 `with` 앞에서
  고르지만, 값을 락 앞에서 재면 그 사이 남이 저장한 것을 절대값으로 덮는다.
- 끄기(`setpoint_c is None`) 전환점은 건너뛴다 — 밀 값이 없고, 밀면 안 켜는 시간대에
  온도가 선다.
- 연속 입력 제한은 **첫 쓰기에서 한 번만** 잰다. 뒤 좌표에서 다시 재면 이 트랜잭션이 방금
  남긴 이력을 자기가 읽어 제 누름을 연타로 거절한다.
- 요일·시각은 매장 벽시계(KST)다. `self.clock()` 은 UTC 라 `to_kst` 로 접고 쓴다.
"""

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
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.services.zone.feedback_adjust_service import FeedbackAdjustService
from app.core.domain.services.zone.feedback_guard_service import FeedbackGuardService
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.domain.services.zone.zone_schedule_write_service import (
    ZoneScheduleWriteService,
)
from app.core.ports.repositories.feedback_repository import FeedbackRepository
from app.core.ports.repositories.zone_repository import ZoneRepository
from app.core.ports.repositories.zone_schedule_change_repository import (
    ZoneScheduleChangeRepository,
)
from app.core.ports.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)


class ScheduleAdjustResult(BaseModel):
    """접수한 피드백이 **시간표에 무엇을 했나** — 응답에 함께 실린다.

    NOTE **결과를 알리지 않고 넘어가지 않기 위해 있는 필드다.** 냉방이 꺼진 구간에서 누른
    요청은 접수는 되지만 조정할 값이 없는데, 그 사실이 응답에 없으면 화면은 성공만 보고
    아무 설명도 못 한다 — 그것이 1차 파일럿 불만 #4("눌러도 안 올라간다")가 났던 모양이다.

    **거절은 여기 담기지 않는다.** 안전 범위 초과(409)와 연속 입력 제한(429)은 응답이 아니라
    예외로 나가고, 그 요청은 `comfort_feedback` 에도 아무 행을 남기지 않는다 —
    `WorkOrderCloseResult.outcome` 이 같은 위치에서 같은 모양을 쓴다(실패 종류를 Literal 에
    적어 두되 오늘 그 값으로 나가는 응답은 없다).
    """

    # 응답 본문의 일부 그 자체다 — 라우터가 이 결과를 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    # APPLIED = 누른 시각부터 그 요일 끝까지의 설정 온도가 실제로 바뀌었다. OFF_RUN = 지금이
    # 냉방이 꺼진 구간이라 조정할 값이 없었다(앞선 전환점이 아예 없는 시각도 여기다 — 각
    # 요일은 00:00 에 꺼진 상태로 시작한다).
    outcome: Literal["APPLIED", "OFF_RUN"]
    zone_id: UUID  # 조정 대상 존. 좌표(요일·시각)는 싣지 않는다 — 그것을 읽는 곳은 이력 조회 API 다
    # **누른 시각부터의** 설정 온도. `OFF_RUN` 이면 None 이고, 그때 화면이 할 말은 "지금은
    # 냉방을 안 하는 시간이라 바꿀 값이 없어요" 다.
    setpoint_c: Optional[int] = None
    # 확장 손잡이 — 이 조정이 남긴 이력 묶음. `OFF_RUN` 이면 남긴 것이 없어 None 이다.
    group_id: Optional[UUID] = None
    # **이 조정이 효력을 잃는 때** — 마지막으로 민 전환점 다음의 전환 시각(KST 벽시계).
    # 그 뒤에 전환점이 없어 그 요일 끝까지 가면 `None` 이고, `OFF_RUN` 이면 민 것이 없으니
    # 잃을 효력도 없어 역시 `None` 이다.
    # 시각이지만 **건드린 좌표가 아니다** — 우리가 안 건드린 다음 전환점이 어디서 이 조정을
    # 닫는가라는 요약이라, 위 `zone_id` 줄의 "좌표는 안 싣는다" 와 부딪히지 않는다.
    effective_until: Optional[time] = None
    # 누른 시각과 `effective_until` 사이에 **냉방이 꺼지는 전환점이 끼어 있는가.** 끼어 있으면
    # 조정이 닿는 시간이 한 덩어리가 아니라 토막이라, 화면이 끝 시각을 말하면 꺼진 토막까지
    # 켜는 것으로 읽힌다(본죽 평일 14:30 끄기·16:00 켜기가 그 모양이다). `OFF_RUN` 이면 민
    # 구간 자체가 없어 거짓이다.
    # **서버는 여기까지만 낸다** — 이 둘로 어떤 문장을 고를지는 화면이 정한다.
    interrupted_by_off_run: bool = False


class FeedbackReceiptResult(BaseModel):
    """`CreateFeedbackUsecase.execute` 의 반환값.

    무엇을 접수했는지는 싣지 않는다. 보낸 쪽이 이미 알고 있다. 대신 **우리가 그 요청으로
    무엇을 했는지**는 싣는다(`schedule`) — 그건 보낸 쪽이 모르는 사실이다.
    """

    feedback_id: str  # 저장된 행의 uuid7. 문자열이다 — 앱은 이 값을 되짚을 때만 쓴다
    created_at: str  # 저장소가 되읽어 준 시각. UTC 오프셋이 붙은 ISO 8601
    # 시간표를 건드린 경로가 아니면 `None` 이다 — `zone_id` 를 안 보낸 누름이 그것이다.
    schedule: Optional[ScheduleAdjustResult] = None


class _AdjustPlan(BaseModel):
    """**어느 좌표들을 건드릴 것인가** — 값은 아직 정해지지 않았다.

    조정 후 값을 안 든다. 그 값은 락이 잡은 진짜 값에서 ±1℃ 해야 나오고, 그 자리는 저장소
    콜백 안이다(`_press_under_lock`·`_step_under_lock`) — 여기서 미리 계산해 두면 그 절대값이
    락 안의 진짜 값을 덮어, 그 사이에 저장된 운영자의 편집이 이력에만 남고 시간표에서는
    사라진다.

    이것이 서 있다는 사실이 말하는 것은 *"누른 시각이 냉방을 하는 구간이다"* 하나다 — 통과
    여부는 락 뒤에서 한 번 더 묻는다.
    """

    model_config = ConfigDict(frozen=True)

    store_id: UUID  # 매장 소속. 쓰기 슬롯이 이 값으로 `zones` 조인 조건을 건다
    zone_id: UUID  # 조정 대상 존. **호출자가 정한 값이지 읽어 온 엔티티가 든 값이 아니다**(포트 docstring)
    iso_weekday: int  # 누른 시각의 요일(KST). 1=월 … 7=일
    at: time  # 누른 시각(KST). 여기에 전환점이 선다
    # 누른 좌표에 **이미 서 있는** 전환점. `None` 이면 새로 세운다 — 좌표가 PK 라 있는 자리에
    # 또 세우면 저장소가 `ValueError` 를 낸다. **값은 락 안에서 다시 읽으므로** 여기 실린
    # `setpoint_c` 는 "그때 그랬다" 는 기록일 뿐 조정의 재료가 아니다.
    pressed: Optional[ZoneSchedule] = None
    # 같은 요일에서 누른 시각 **뒤**에 오는 전환점들, 시각 오름차순. 끄기는 빠져 있다 —
    # 밀 값이 없다. 좌표만 쓴다(값은 락 안에서 다시 본다).
    later: list[ZoneSchedule] = []
    # 아래 둘은 건드릴 좌표가 아니라 **그 조정이 어디까지 닿는가**이고, 접수증이 그대로
    # 싣는다(`ScheduleAdjustResult` 의 같은 이름 두 필드). 여기 함께 실리는 것은 재료가 같아서다
    # — 끄기까지 든 "그 시각 뒤 전환점 전부" 를 `_plan_adjust` 가 한 번 읽어 셋을 다 낸다.
    effective_until: Optional[time] = None
    interrupted_by_off_run: bool = False


class CreateFeedbackUsecase:
    """쾌적도 피드백을 접수하고, 누른 시각부터 그 요일 끝까지의 설정 온도를 1도 조정한다."""

    def __init__(
        self,
        feedback_repository: FeedbackRepository,
        zone_repository: ZoneRepository,
        zone_schedule_change_repository: ZoneScheduleChangeRepository,
        zone_schedule_service: ZoneScheduleService,
        feedback_adjust_service: FeedbackAdjustService,
        feedback_guard_service: FeedbackGuardService,
        zone_schedule_write_service: ZoneScheduleWriteService,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.feedback_repository = feedback_repository
        self.zone_repository = zone_repository
        self.zone_schedule_change_repository = zone_schedule_change_repository
        self.zone_schedule_service = zone_schedule_service
        self.feedback_adjust_service = feedback_adjust_service
        self.feedback_guard_service = feedback_guard_service
        self.zone_schedule_write_service = zone_schedule_write_service
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(
        self,
        session: MobileSession,
        feedback_type: FeedbackType,
        zone_id: UUID | None = None,
    ) -> FeedbackReceiptResult:
        """피드백을 접수한다. `zone_id` 와 함께 오면 오늘 남은 시간의 설정 온도도 조정한다.

        조정 대상은 **누른 시각에 세우는 전환점과 그 요일에서 그 뒤에 오는 전환점 전부**이고,
        냉방이 꺼진 구간이면 접수만 하고 조정은 건너뛴다. 거절(안전 범위 초과·연속 입력
        제한)은 존 락 안에서 나고, 그 요청은 경계가 통째로 되감기므로 어느 표에도 행이 남지
        않는다 — **좌표 하나가 막으면 전부 거절**이다.

        단계별 상세는 본문의 번호 주석에 있다.

        Args:
            session: 모바일 세션. 매장·회원 소속은 여기 담긴 값으로만 정해진다.
            feedback_type: 피드백 종류. 앱 표기(`"down"`)를 이 값으로 바꾸는 일은
                `FeedbackRequest` 가 이미 했다 — 여기 오는 값은 둘 중 하나임이 보장된다.
            zone_id: 손님이 저장된 공간. **선택이다** — 앱이 자기 존을 고르는 화면이 아직 없어
                (미결 Q3) 안 오는 것이 오늘의 정상이고, 그때 이 소속은 NULL 로 남고 시간표도
                조정되지 않는다.
        Returns:
            접수 결과. `created_at` 은 우리가 읽은 시각이 아니라 **저장소가 되읽어 준 값**이다
            (아래 NOTE). `schedule` 은 시간표를 건드린 경로일 때만 채워진다.
        Raises:
            AppException: 보낸 존이 이 매장 것이 아니면(없는 존 포함) ZONE_NOT_IN_STORE,
                건드릴 좌표 **하나라도** 조정 후 값이 안전 범위 밖이면
                ZONE_SCHEDULE_LIMIT_REACHED(409) — 그 좌표가 detail 에 실린다 —,
                직전 조정 뒤로 덜 기다렸으면 ZONE_SCHEDULE_COOLDOWN(429), 누른 좌표가 고르는
                사이에 차 버렸으면 ZONE_SCHEDULE_DUPLICATE(400).
        """
        # 이 시각은 엔티티를 세우는 재료일 뿐이다 — 저장되는 `created_at` 은 DB 시계이고
        # 저장소가 되읽어 준다.
        now = self.clock()
        store_id = UUID(session.store_id)
        member_id = UUID(session.member_id)

        # 1 매장 소속 확인. 남의 매장 존과 없는 존이 같은 `None` 인 것은 의도다 — 가르면
        #   남의 매장 존 id 를 넣어 보는 것만으로 그 id 의 실재 여부가 샌다.
        if zone_id is not None and self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)

        # 2 조정 대상들을 고른다. 읽기뿐이다 — 꺼진 구간이면 `None` 이고, 그것은 거절이
        #   아니라 접수증에 실리는 결과다.
        plan = self._plan_adjust(store_id=store_id, zone_id=zone_id, now=now) if zone_id is not None else None

        # 3 `comfort_feedback`·시간표·이력을 한 경계 안에서 저장한다.
        #
        #   **거절도 이 안에서 난다** — 연속 입력 제한과 안전 범위는 존 락 뒤라야 낡은 값
        #   위에 안 선다. 거절된 누름은 여기까지 왔다가 통째로 되감긴다.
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

        adjust = self._receipt_adjust(zone_id=zone_id, plan=plan, saved=saved, group_id=group_id)

        # 4 응답이 무엇을 접수했는지 안 싣는다 — 되짚을 유일한 곳이 이 로그다. 조정하지
        #   못한 이유도 여기에만 남는다(이력 표는 조정된 것만 든다).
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

    def _plan_adjust(self, *, store_id: UUID, zone_id: UUID, now: datetime) -> _AdjustPlan | None:
        """조정할 **좌표들을 고른다.** 아무것도 저장하지 않고, 거절도 여기서 안 난다.

        **조정 대상 경로임은 호출자가 이미 확인했다** — `zone_id` 가 실려 왔다. 여기서 다시
        확인하지 않는 것은 그 판정이 응답의 `schedule` 필드도 함께 결정하기 때문이다
        (두 벌이면 서로 어긋난다).

        `None` 은 "거절이 아니라 조정할 값이 없다" 하나뿐이다 — 누른 시각이 냉방이 꺼진
        구간이다. **그 판정이 먼저다**: 안 하면 영업이 끝난 시각의 누름이 꺼져 있어야 할
        시간에 전환점을 세운다.

        **값은 여기서 안 정한다.** 조정 폭도 연속 입력 제한도 존 락 뒤라야 뜻이 서고, 그
        자리는 쓰기 슬롯의 콜백이다(모듈 docstring). 여기 남는 것은 *"어느 좌표를 세우고 어느
        좌표를 미는가"*, 그리고 **그 조정이 어디까지 닿는가** 둘이다 — 어느 쪽도 값이 아니라
        좌표의 일이고, 그 좌표는 벽시계가 정하지 남의 저장이 정하지 않는다.
        """
        # 시간표 좌표(요일·시각)는 매장 벽시계(KST) 다 — `now`(UTC)를 그대로 쓰면 어긋난다.
        local = to_kst(now)
        coordinate = {
            "store_id": store_id,
            "zone_id": zone_id,
            "iso_weekday": local.isoweekday(),
            "at": local.time(),
        }
        run = self.zone_schedule_service.run_of(**coordinate)
        if run is None or run.setpoint_c is None:
            # 냉방이 꺼진 구간. 접수는 그대로 진행하고, 그 사실이 응답에 실린다.
            return None
        remaining = self.zone_schedule_service.switches_after(**coordinate)
        # 끄기는 뺀다 — 밀 값이 없다. 그 전환점은 제자리에 남아 구간을 그대로 닫는다.
        later = [switch for switch in remaining if switch.setpoint_c is not None]
        # 조정이 닿는 끝은 **마지막으로 미는 전환점 다음**이다. 밀 것이 하나도 없으면 누른
        # 시각 자체가 마지막이고, 그 뒤가 아예 없으면 조정은 그 요일 끝까지 간다(`None`).
        last_at = later[-1].at if later else coordinate["at"]
        beyond = [switch for switch in remaining if switch.at > last_at]
        return _AdjustPlan(
            store_id=store_id,
            zone_id=zone_id,
            iso_weekday=coordinate["iso_weekday"],
            at=coordinate["at"],
            # 누른 시각에 전환점이 이미 서 있으면 그것을 고친다 — 같은 좌표에 또 세우면 PK 가
            # 막는다. `run_of` 가 같은 시각을 포함하므로 그 답이 곧 이 판정이다.
            pressed=run if run.at == coordinate["at"] else None,
            later=later,
            effective_until=beyond[0].at if beyond else None,
            # 끝에 선 끄기는 조정을 **닫는** 것이지 토막 내는 것이 아니라, 그 앞의 것만 센다.
            interrupted_by_off_run=any(
                switch.setpoint_c is None and switch.at < last_at for switch in remaining
            ),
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
        """누른 좌표를 세우거나 고치고, 그 뒤 전환점들을 민다. **트랜잭션 안에서만 부른다.**

        건드리는 것은 **누른 좌표 하나와 그 요일에 남은 전환점 전부**다. 좌표마다 시간표와
        이력이 한 덩어리로 저장되는 것은 도메인 서비스가 지고(`ZoneScheduleWriteService`),
        그 편집들이 서로에게도 한 덩어리인 것은 이 메서드를 감싼 창구의 경계가 진다.
        여기 남는 것은 **어느 좌표를 어느 차례로 건드릴 것인가**와 **실패를 어느 채널 어휘로
        옮길 것인가** 둘뿐이다 — 얼마로 고칠지는 콜백이 락 안에서 정한다.

        **누른 좌표가 먼저다.** 존 락은 첫 쓰기의 첫 단계가 잡고 커밋까지 쥐므로, 연속 입력
        제한이 그 콜백에서 한 번 돌면 뒤엣것들은 이미 같은 락 안이다.

        묶음(`group_id`)은 하나다: 되돌릴 때 묶음째 가야 하고, 확장도 이 묶음에 얹힌다.

        Returns:
            저장된 전환점들 — **저장소가 되읽어 준 것**이고 첫 칸이 누른 좌표다. 응답의 설정
            온도가 이 값이라야 화면이 보는 값과 표에 남은 값이 갈리지 않는다.

        Raises:
            AppException: 1단계와 여기 사이에 존이나 그 전환점이 사라졌으면
                ZONE_NOT_IN_STORE, 누른 좌표가 그 사이에 차 버렸으면
                ZONE_SCHEDULE_DUPLICATE, 콜백이 낸 거절이면 그 어휘 그대로 — 어느 쪽이든
                트랜잭션이 롤백하므로 `comfort_feedback` 에 남는 것도 없다.
        """
        common = {
            "store_id": plan.store_id,
            "zone_id": plan.zone_id,
            "group_id": group_id,
            "cause": ScheduleChangeCause.FEEDBACK,
            "actor_member_id": member_id,
            "now": now,
        }
        saved = [self._write_press(plan, feedback_type=feedback_type, now=now, common=common)]
        for target in plan.later:
            moved = self.zone_schedule_write_service.update(
                iso_weekday=target.iso_weekday,
                at=target.at,
                # 미는 값의 재료는 **그 좌표가 락 안에서 든 값**이다 — 계획할 때 읽은 값을
                # 쓰면 그 사이의 편집을 절대값으로 덮는다.
                mutate=lambda schedule: self._step_under_lock(
                    schedule, current_c=schedule.setpoint_c, feedback_type=feedback_type
                ),
                **common,
            )
            if moved is None:
                raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)
            saved.append(moved)
        return saved

    def _write_press(
        self,
        plan: _AdjustPlan,
        *,
        feedback_type: FeedbackType,
        now: datetime,
        common: dict,
    ) -> ZoneSchedule:
        """누른 좌표 하나 — 비어 있으면 세우고, 이미 있으면 고친다.

        두 갈래가 같은 콜백을 먹는다(`_press_under_lock`) — 세우든 고치든 재료는 *"락 안에서
        본 지금 설정값"* 하나라, 갈래마다 다른 값을 쓰면 같은 누름이 좌표에 따라 다른 폭으로
        움직인다.

        Raises:
            AppException: 존이 사라졌으면 ZONE_NOT_IN_STORE, 고르고 나서 그 좌표에 남이
                전환점을 세웠으면 ZONE_SCHEDULE_DUPLICATE.
        """

        def press(schedule: ZoneSchedule) -> int | None:
            return self._press_under_lock(schedule, plan=plan, feedback_type=feedback_type, now=now)

        if plan.pressed is not None:
            # 고치는 갈래는 잠근 행이 곧 그 시각의 값이라 쓰기 서비스가 `before_c` 를 스스로 든다.
            updated = self.zone_schedule_write_service.update(
                iso_weekday=plan.iso_weekday, at=plan.at, mutate=press, **common
            )
            if updated is None:
                raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)
            return updated

        # 값 없이 세운다 — 세울 값도, 이력에 실을 조정 전 값도 콜백이 락 안에서 정한다.
        try:
            created = self.zone_schedule_write_service.create(
                schedule=ZoneSchedule(zone_id=plan.zone_id, iso_weekday=plan.iso_weekday, at=plan.at),
                mutate=press,
                **common,
            )
        except ValueError as error:
            # 고르는 것과 세우는 것 사이에 남이 그 좌표를 차지했다. 편집 창구와 같은 어휘로 접는다.
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE, detail=str(error)) from error
        if created is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)
        return created

    def _press_under_lock(
        self,
        schedule: ZoneSchedule,
        *,
        plan: _AdjustPlan,
        feedback_type: FeedbackType,
        now: datetime,
    ) -> int | None:
        """**존 락 안이다.** 지금 눌러도 되는지 묻고, 누른 시각의 설정값에서 한 걸음 옮긴다.

        저장소가 존을 잠근 뒤에만 불리고(쓰기 슬롯의 첫 단계), 여기서 예외가 나가면 그 문장은
        발행되지 않는다. **요청의 첫 쓰기가 이것이라** 연속 입력 제한이 여기 있다.

        - **연속 입력 제한.** 기준은 시간표가 마지막으로 조정된 시각이고 사유를 구분하지
          않는다 — 운영자가 방금 고친 값도 손님은 아직 체감하지 못했으므로 기다림의 근거가
          같다. 락 앞에서 재면 같은 존을 거의 동시에 누른 둘이 **둘 다** 빈 이력을 읽고
          통과한다(락은 쓰기만 줄 세운다). 락 뒤에서는 뒤엣것이 앞엣것의 이력을 보므로 그
          연타가 닫힌다 — `find_latest_group` 이 `read_tx` 라 이 트랜잭션의 세션으로 읽는다.
        - **한 걸음의 재료를 락 안에서 다시 읽는다.** 세우는 갈래에서는 그 값이 이 엔티티가
          아니라 **누른 시각을 지배하는 앞선 전환점**에 있고, 그 전환점은 이 요청이 잠그는
          행이 아니다. 계획할 때 읽은 값을 쓰면 그 사이에 운영자가 고친 값이 ±1℃ 로 설명
          안 되는 걸음이 되어 시간표에서 조용히 사라진다.
        - **그 사이에 꺼졌으면 접는다.** 고를 때는 켜져 있었는데 락을 잡아 보니 꺼져 있으면
          조정할 값이 없다(`_step_under_lock`).

        Returns:
            한 걸음의 재료였던 값 — **누른 시각을 지배하던 조정 전 설정 온도**다. 세우는
            갈래에서 이 값이 이력의 `before_c` 가 되고(`ZoneScheduleWriteService.create`),
            그것이 곧 확장이 *"같은 온도이던 다른 시간대"* 를 고를 때 쓰는 기준이다 — 빈
            좌표에 세운 행은 그 기준을 여기서 말하지 않으면 어디서도 못 읽는다.

        Raises:
            AppException: 덜 기다렸으면 ZONE_SCHEDULE_COOLDOWN, 조정할 값이 없거나 조정 후
                값이 안전 범위 밖이면 ZONE_SCHEDULE_LIMIT_REACHED.
        """
        self._ensure_cooldown_passed(zone_id=plan.zone_id, now=now)
        run = self.zone_schedule_service.run_of(
            store_id=plan.store_id, zone_id=plan.zone_id, iso_weekday=plan.iso_weekday, at=plan.at
        )
        current_c = run.setpoint_c if run is not None else None
        self._step_under_lock(schedule, current_c=current_c, feedback_type=feedback_type)
        return current_c

    def _ensure_cooldown_passed(self, *, zone_id: UUID, now: datetime) -> None:
        """직전 조정 뒤로 충분히 기다렸나. **한 요청에서 한 번만 부른다**(첫 쓰기의 콜백).

        두 번째 좌표에서 또 부르면 이 트랜잭션이 방금 남긴 이력 행을 자기가 읽어, 자기
        누름을 연타로 거절한다.

        Raises:
            AppException: 덜 기다렸으면 ZONE_SCHEDULE_COOLDOWN.
        """
        latest = self.zone_schedule_change_repository.find_latest_group(zone_id=zone_id)
        last_applied_at = max((change.created_at for change in latest), default=None)
        try:
            self.feedback_guard_service.ensure_cooldown_passed(last_applied_at, now)
        except ValueError as error:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_COOLDOWN, detail=str(error)) from error

    def _step_under_lock(
        self,
        schedule: ZoneSchedule,
        *,
        current_c: int | None,
        feedback_type: FeedbackType,
    ) -> None:
        """락이 잡은 값에서 한 걸음. **거절 메시지에 어느 좌표가 막았는지를 싣는다.**

        전환점 하나가 안전 범위에 걸리면 그 누름은 통째로 거절되므로(경계가 되감는다), 어느
        좌표였는지를 말하지 않으면 사장님은 30℃ 인 칸 하나 때문에 막힌 것을 알 길이 없다.
        범위 숫자 자체는 안 싣는다 — 그 값의 정본은 엔티티다(`MIN/MAX_SETPOINT_C`).

        범위 검증을 손으로 다시 하지 않는다 — 대입 그 자체가 검증이다(`ZoneSchedule` 이
        `validate_assignment` 를 켜 뒀고, 그 모델이 범위 규칙의 유일한 소유자다).

        Args:
            schedule: 저장소가 잠근(또는 세울) 전환점. 제자리에서 고친다.
            current_c: 한 걸음의 재료. `None` 이면 지금 조정할 값이 없다는 뜻이다.
            feedback_type: 손님이 누른 방향.

        Raises:
            AppException: 조정할 값이 없거나 조정 후 값이 안전 범위 밖이면
                ZONE_SCHEDULE_LIMIT_REACHED.
        """
        if current_c is None:
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED,
                detail=f"{schedule.iso_weekday}요일 {schedule.at}: 그 사이에 이 구간이 꺼져 조정할 값이 없습니다",
            )
        try:
            schedule.setpoint_c = self.feedback_adjust_service.adjusted_setpoint(current_c, feedback_type)
        except ValidationError as error:
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED,
                detail=f"{schedule.iso_weekday}요일 {schedule.at}: {error}",
            ) from error

    @staticmethod
    def _receipt_adjust(
        *,
        zone_id: UUID | None,
        plan: _AdjustPlan | None,
        saved: list[ZoneSchedule] | None,
        group_id: UUID | None,
    ) -> ScheduleAdjustResult | None:
        """응답에 실을 조정 결과. 시간표를 건드릴 경로가 아니었으면 `None` 이다.

        설정 온도는 **저장된 전환점에서 읽는다** — 우리가 계산한 값이 아니다. 조정이 락 안의
        값 위에서 이뤄지므로 그 둘은 갈릴 수 있고, 그때 화면이 배우는 것은 표에 남은 쪽이어야
        한다. 여럿을 저장했어도 화면이 말할 값은 **누른 좌표의 것**이라 첫 칸을 읽는다 —
        뒤엣것들은 같은 폭으로 밀렸을 뿐 서로 값이 다르다.

        **조정이 닿는 끝은 계획에서 읽는다.** 그것은 값이 아니라 좌표가 정하는 사실이고,
        좌표는 락 안에서 안 움직인다 — 쓰기 슬롯은 받은 좌표의 행을 제자리에서 고칠 뿐이다.
        """
        if zone_id is None:
            return None
        if plan is None or not saved:
            return ScheduleAdjustResult(outcome="OFF_RUN", zone_id=zone_id)
        return ScheduleAdjustResult(
            outcome="APPLIED",
            zone_id=zone_id,
            setpoint_c=saved[0].setpoint_c,
            group_id=group_id,
            effective_until=plan.effective_until,
            interrupted_by_off_run=plan.interrupted_by_off_run,
        )
