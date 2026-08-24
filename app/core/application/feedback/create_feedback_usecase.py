"""application · Usecase — 쾌적도 피드백을 접수하고, 존 시간표의 설정 온도를 조정한다.

앱의 "더워요 / 추워요 / 자동제어 중지" 버튼이 여기로 온다. 하는 일은 둘이다 — 세션이 가리키는
매장·회원 아래로 `comfort_feedback` 에 한 행을 남기고, 온도 버튼이 `zone_id` 와 함께 오면
지금 시각이 속한 시간표 구간의 설정 온도를 1도 조정한다. `comfort_feedback` 을 읽는 쪽은
모바일 홈의 자동제어 라벨과 최근 이벤트 피드 둘이고, 조정된 시간표를 읽는 쪽은 존 시간표
조회 API 와 변경 이력 조회 API 다.

- 세션에서 매장·회원을 꺼내 엔티티를 만들고, 저장소 포트에 넘긴 뒤 그 결과를 응답으로 돌린다.
- 값 규칙은 여기서 정하지 않는다 — 조정 폭과 방향은 `feedback_adjust_service`, 안전 범위와
  연속 입력 제한은 `feedback_guard_service`, 지금 시각이 속한 구간을 찾는 것은
  `zone_schedule_service.run_of` 가 맡는다. 이 파일이 하는 일은 **그들이 낸 `ValueError` 를
  HTTP 에러 코드로 옮기고 호출 순서를 정하는 것**이다.
- **읽기는 트랜잭션 밖, 쓰기는 트랜잭션 안이다.** 시간표와 마지막 변경 이력은 `with` 앞에서
  읽어 값만 들고 들어가고(UnitOfWork 포트 docstring 의 규약), `comfort_feedback`·시간표·
  변경 이력 셋을 한 트랜잭션으로 묶는다. 나뉘면 시간표는 바뀌었는데 되돌릴 이력이 없는
  상태가 생기고, 그때 되돌리기 API 는 그 변경을 취소하지 못한다.
- **거절은 전부 저장 전에 한다.** 안전 범위 초과나 연속 입력 제한에 걸린 요청은
  `comfort_feedback` 에도 시간표에도 아무 행을 남기지 않는다 — 남기면 "눌렀다는 기록은
  있는데 아무 일도 안 일어난 행" 이 섞여 다음 연속 입력 판정의 입력이 된다.
- **`zone_id` 는 선택이고, 오면 매장 소속을 여기서 확인한다.** 앱이 `zone_id` 를 안 보내면
  매장 소속만 남는다(NULL) — 앱과 동시 배포가 아니라 그 상태가 정상이다. 보냈다면 그 존이
  세션의 매장 것인지 확인하고, 아니면 저장하지 않는다. 이 확인을 여기서 하는 이유는 세션이
  여기까지만 전달되기 때문이다(DTO 는 세션을 모르고, 엔티티는 다른 행을 조회할 수 없다).
  **시간표 조정도 이 소속 확인에 의존한다** — `zone_id` 가 없으면 조정할 시간표가 없다.
- NOTE **`PAUSE_AUTOMATION` 은 자동제어를 멈추지 않는다.** 제어 경로에 `comfort_feedback` 을
  읽는 곳이 없다 — 이 값은 화면 문구 두 곳으로만 흐른다. 이름이 실제 동작과 다르고,
  자동제어가 돌아오는 날 함께 볼 일이다. **M 항목으로 모드가 생겼다. 흡수 여부는 축 3.**

## 시간대 변환을 할 위치가 여기 한 곳이다

"지금 몇 요일 몇 시인가" 를 `self.clock()` 이 낸 값에서 바로 읽는다(`_now_coordinate`).
그 시계는 UTC 라 **KST 변환이 아직 없고**, 그것이 이 작업이 남긴 부채다 — 이 레포에서
`ZoneInfo` 를 쓰는 파일은 `store_schedule_service.py` 하나뿐이고 그 수를 여기서 늘리지
않는다. 변환은 5분 틱이 생기는 축 3 의 일이고, 그날 고칠 위치가 이 파일에서 한 곳이도록
좌표 계산을 helper 하나에 모아 뒀다.
"""

import logging
from datetime import datetime, time
from typing import Callable, Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.domain.models import ComfortFeedback
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from app.core.domain.services.zone import (
    feedback_guard_service,
    feedback_adjust_service,
    zone_schedule_service,
)
from app.core.ports.repositories.feedback_repository import FeedbackRepository
from app.core.ports.repositories.zone_repository import ZoneRepository
from app.core.ports.repositories.zone_schedule_change_repository import (
    ZoneScheduleChangeRepository,
)
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository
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

    # APPLIED = 그 구간의 설정 온도가 실제로 바뀌었다. OFF_RUN = 지금이 냉방이 꺼진 구간이라
    # 조정할 값이 없었다(앞선 전환점이 아예 없는 시각도 여기다 — 각 요일은 00:00 에 꺼진
    # 상태로 시작한다).
    outcome: Literal["APPLIED", "OFF_RUN"]
    zone_id: UUID  # 조정 대상 존. 좌표(요일·시각)는 싣지 않는다 — 그것을 읽는 곳은 이력 조회 API 다
    # 조정 후 설정 온도. `OFF_RUN` 이면 None 이고, 그때 화면이 할 말은 "지금은 냉방을 안 하는
    # 시간이라 바꿀 값이 없어요" 다.
    setpoint_c: Optional[int] = None
    # 되돌리기용 식별자 — 이 조정이 남긴 이력 묶음. `OFF_RUN` 이면 남긴 것이 없어 None 이다.
    group_id: Optional[UUID] = None


class FeedbackReceiptResult(BaseModel):
    """`CreateFeedbackUsecase.execute` 의 반환값.

    무엇을 접수했는지는 싣지 않는다. 보낸 쪽이 이미 알고 있다. 대신 **우리가 그 요청으로
    무엇을 했는지**는 싣는다(`schedule`) — 그건 보낸 쪽이 모르는 사실이다.
    """

    feedback_id: str  # 저장된 행의 uuid7. 문자열이다 — 앱은 이 값을 되짚을 때만 쓴다
    created_at: str  # 저장소가 되읽어 준 시각. UTC 오프셋이 붙은 ISO 8601
    # 시간표를 건드린 경로가 아니면 `None` 이다 — `zone_id` 를 안 보냈거나, 온도 버튼이
    # 아니거나(`PAUSE_AUTOMATION`). 셋을 구분하지 않는 것은 의도다: 화면이 할 말이 같다.
    schedule: Optional[ScheduleAdjustResult] = None


class _AdjustPlan(BaseModel):
    """조정하기로 정해진 내용 — **아직 아무것도 저장되지 않았다.**

    가드를 전부 통과한 뒤에야 만들어진다. 이것이 존재한다는 사실이 곧 "쓰기만 남았다" 라,
    트랜잭션 안에서 판정을 한 번 더 하는 곳이 없다.
    """

    model_config = ConfigDict(frozen=True)

    store_id: UUID  # 매장 소속. 교체 슬롯이 이 값으로 `zones` 조인 조건을 건다
    zone_id: UUID  # 조정 대상 존. **호출자가 정한 값이지 읽어 온 엔티티가 든 값이 아니다**(포트 docstring)
    run: ZoneSchedule  # 조정 대상 구간을 여는 전환점. 좌표(요일·시각)가 이력에 값으로 복사된다
    after_c: int  # 조정 후 값. 안전 범위 안임을 하드리밋 가드가 이미 확인했다
    schedules: list[ZoneSchedule]  # 그 존의 전환점 전량 — 통짜 교체라 전부 다시 저장한다


class CreateFeedbackUsecase:
    """쾌적도 피드백을 접수하고, 지금 시각이 속한 구간의 설정 온도를 1도 조정한다."""

    def __init__(
        self,
        feedback_repository: FeedbackRepository,
        zone_repository: ZoneRepository,
        zone_schedule_repository: ZoneScheduleRepository,
        zone_schedule_change_repository: ZoneScheduleChangeRepository,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.feedback_repository = feedback_repository
        self.zone_repository = zone_repository
        self.zone_schedule_repository = zone_schedule_repository
        self.zone_schedule_change_repository = zone_schedule_change_repository
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(
        self,
        session: MobileSession,
        feedback_type: FeedbackType,
        zone_id: UUID | None = None,
    ) -> FeedbackReceiptResult:
        """피드백을 접수한다. 온도 버튼이 `zone_id` 와 함께 오면 그 구간의 설정 온도도 조정한다.

        앱 버튼 셋 중 `TOO_HOT`·`TOO_COLD` 만 온도를 조정하고 `PAUSE_AUTOMATION` 은 접수만
        된다. 조정 대상은 지금 시각이 속한 시간표 구간이고, 냉방이 꺼진 구간이면 접수만 하고
        조정은 건너뛴다. 거절(안전 범위 초과·연속 입력 제한)은 전부 저장 전에 나므로 거절된
        요청은 어느 표에도 행을 남기지 않는다.

        단계별 상세는 본문의 번호 주석에 있다.

        Args:
            session: 모바일 세션. 매장·회원 소속은 여기 담긴 값으로만 정해진다.
            feedback_type: 피드백 종류. 앱 표기(`"hot"`)를 이 값으로 바꾸는 일은
                `FeedbackRequest` 가 이미 했다 — 여기 오는 값은 셋 중 하나임이 보장된다.
            zone_id: 손님이 앉은 공간. **선택이다** — 앱이 자기 존을 고르는 화면이 아직 없어
                (미결 Q3) 안 오는 것이 오늘의 정상이고, 그때 이 소속은 NULL 로 남고 시간표도
                조정되지 않는다.
        Returns:
            접수 결과. `created_at` 은 우리가 읽은 시각이 아니라 **저장소가 되읽어 준 값**이다
            (아래 NOTE). `schedule` 은 시간표를 건드린 경로일 때만 채워진다.
        Raises:
            AppException: 보낸 존이 이 매장 것이 아니면(없는 존 포함) ZONE_NOT_IN_STORE,
                조정 후 값이 안전 범위 밖이면 ZONE_SCHEDULE_LIMIT_REACHED(409),
                직전 조정 뒤로 덜 기다렸으면 ZONE_SCHEDULE_COOLDOWN(429).
        """
        # NOTE `self.clock()` 이 읽은 값은 `comfort_feedback.created_at` 에 **저장되지 않는다.**
        # 그 컬럼은 DB 시계를 유지한다(30분 창 비교·커서 정렬이 그 값을 쓴다). `record` 가 `now` 를
        # 요구하므로 엔티티를 만들려면 읽어야 할 뿐이고, 저장된 시각은 저장소가 RETURNING 으로
        # 되읽어 준다 — 아래 `feedback.created_at` 이 그것이다. 시간표 이력도 같은 규약이다.
        now = self.clock()
        store_id = UUID(session.store_id)
        member_id = UUID(session.member_id)

        # 1 매장 소속 확인. 저장소가 매장 조건을 함께 걸어 조회하므로, 남의 매장 존과 없는 존이
        #   여기서는 같은 `None` 이다 — 구분하지 않는 것이 의도다(구분하면 남의 매장 존 id 를
        #   넣어 보는 것만으로 그 id 의 실재 여부가 샌다). 이 확인과 아래 저장 사이에는 틈이
        #   있지만, 그 사이에 존이 지워져도 마지막 방어선은 FK 와 교체 슬롯의 락 SELECT 다.
        if zone_id is not None and self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)

        # 2 조정 내용을 계산한다. 읽기와 판정만 있고 쓰기가 없다 — 거절이 여기서 나야
        #   `comfort_feedback` 에 헛 행이 안 남는다. 이 판정 하나가 아래 둘을 함께 결정한다:
        #   조정을 계산할 것인가, 응답에 `schedule` 필드를 실을 것인가.
        adjusting = zone_id is not None and feedback_adjust_service.is_temperature_complaint(feedback_type)
        plan = (
            self._plan_adjust(store_id=store_id, zone_id=zone_id, feedback_type=feedback_type, now=now)
            if adjusting
            else None
        )

        # 3 `comfort_feedback`·시간표·변경 이력을 한 트랜잭션 안에서 저장한다. 조정이 없으면
        #   `comfort_feedback` 한 행뿐이고, 그때도 트랜잭션을 여는 것은 경로를 하나로 두기
        #   위해서다(합류 규약이라 중첩 비용이 없다).
        group_id = uuid7() if plan is not None else None
        with self.unit_of_work:
            # 필드를 여기서 만지지 않는다(검증·uuid7 은 `record` 책임).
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
                self._apply_adjust(plan, member_id=member_id, group_id=group_id, now=now)

        adjust = self._receipt_adjust(adjusting=adjusting, zone_id=zone_id, plan=plan, group_id=group_id)

        # 4 응답에는 무엇을 접수했는지가 실리지 않는다 — 되짚을 유일한 곳이 이 로그다.
        #   존은 **저장된 값**을 싣는다(안 보냈으면 None) — 요청 값이 아니라 표에 남은 것이
        #   이 사건의 내용이다. 조정 결과도 함께 싣는다: 조정하지 못한 이유를 나중에 되짚을
        #   곳이 이력 표에는 없다(이력은 **조정된 것만** 남는다).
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
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        feedback_type: FeedbackType,
        now: datetime,
    ) -> _AdjustPlan | None:
        """조정 내용을 계산하고, 거절 사유가 있으면 예외로 나간다. **아무것도 저장하지 않는다.**

        **조정 대상 경로임은 호출자가 이미 확인했다** — `zone_id` 가 있고 온도 버튼이다.
        여기서 다시 확인하지 않는 것은 그 판정이 응답의 `schedule` 필드도 함께 결정하기
        때문이다(두 벌이면 서로 어긋난다).

        `None` 은 "거절이 아니라 조정할 값이 없다" 하나뿐이다 — 지금이 냉방이 꺼진 구간이다.
        거절(안전 범위 초과·연속 입력 제한)은 `None` 이 아니라 예외로 나간다.

        Raises:
            AppException: 조정 후 값이 안전 범위 밖이면 ZONE_SCHEDULE_LIMIT_REACHED,
                직전 조정 뒤로 덜 기다렸으면 ZONE_SCHEDULE_COOLDOWN.
        """
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)
        iso_weekday, at = self._now_coordinate(now)
        run = zone_schedule_service.run_of(schedules, iso_weekday, at)
        if run is None or run.setpoint_c is None:
            # 냉방이 꺼진 구간. 접수는 그대로 진행하고, 그 사실이 응답에 실린다.
            return None

        after_c = feedback_adjust_service.adjusted_setpoint(run.setpoint_c, feedback_type)
        try:
            feedback_guard_service.ensure_within_hard_limit(after_c)
        except ValueError as error:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED, detail=str(error)) from error

        # 연속 입력 제한의 기준은 **시간표가 마지막으로 조정된 시각**이고 사유를 구분하지
        # 않는다 — 운영자가 방금 고친 값도 손님은 아직 체감하지 못했으므로 기다림의 근거가
        # 같다. 마지막 묶음만 읽으면 되는 것은 그 묶음이 곧 가장 최근 조정이라서다.
        latest = self.zone_schedule_change_repository.find_latest_group(zone_id=zone_id)
        last_applied_at = max((change.created_at for change in latest), default=None)
        try:
            feedback_guard_service.ensure_cooldown_passed(last_applied_at, now)
        except ValueError as error:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_COOLDOWN, detail=str(error)) from error

        return _AdjustPlan(store_id=store_id, zone_id=zone_id, run=run, after_c=after_c, schedules=schedules)

    def _apply_adjust(
        self,
        plan: _AdjustPlan,
        *,
        member_id: UUID,
        group_id: UUID,
        now: datetime,
    ) -> None:
        """조정한 값을 저장하고 그 조정을 이력으로 남긴다. **트랜잭션 안에서만 부른다.**

        저장은 통짜 교체라(D6) 그 존의 전환점 전량을 다시 넣는다 — 읽어 둔 목록에서 조정된
        좌표 하나만 갈아 끼운 것이 새 목록이다. `model_copy` 로 값을 바꾸지 않는 것은
        엔티티가 대입 검증을 켜 두고 있어도 복사는 그 경로를 지나지 않기 때문이다.

        Raises:
            AppException: 1단계와 여기 사이에 존이 사라졌으면 ZONE_NOT_IN_STORE — 트랜잭션이
                롤백하므로 `comfort_feedback` 에 남는 것도 없다.
        """
        after = ZoneSchedule(
            zone_id=plan.zone_id,
            iso_weekday=plan.run.iso_weekday,
            at=plan.run.at,
            setpoint_c=plan.after_c,
        )
        replaced = [
            after if (s.iso_weekday, s.at) == (plan.run.iso_weekday, plan.run.at) else s
            for s in plan.schedules
        ]

        saved = self.zone_schedule_repository.replace_all(
            store_id=plan.store_id, zone_id=plan.zone_id, schedules=replaced
        )
        if not saved:
            # 넣을 것이 있는데 아무것도 안 남았다 = 소속 확인과 여기 사이에 존이 사라졌다.
            raise AppException(ZoneErrorCode.ZONE_NOT_IN_STORE)

        # 좌표는 **값 복사**다(FK 가 아니다) — 통짜 교체라 참조로 걸면 다음 저장에 이력이
        # 딸려 사라진다. 한 건이어도 자기 `group_id` 를 가진다: 되돌리기가 묶음 한 갈래로
        # 끝나야 확장이 붙는 날 갈래가 둘이 되지 않는다.
        self.zone_schedule_change_repository.record(
            changes=[
                ZoneScheduleChange(
                    id=uuid7(),
                    group_id=group_id,
                    store_id=plan.store_id,
                    zone_id=plan.zone_id,
                    iso_weekday=plan.run.iso_weekday,
                    at=plan.run.at,
                    # 있던 전환점의 값이 바뀐 것이라 `UPDATED` 다 — 좌표는 그대로 남는다.
                    kind=ScheduleChangeKind.UPDATED,
                    before_c=plan.run.setpoint_c,
                    after_c=plan.after_c,
                    cause=ScheduleChangeCause.FEEDBACK,
                    actor_member_id=member_id,
                    created_at=now,
                )
            ]
        )

    @staticmethod
    def _receipt_adjust(
        *,
        adjusting: bool,
        zone_id: UUID | None,
        plan: _AdjustPlan | None,
        group_id: UUID | None,
    ) -> ScheduleAdjustResult | None:
        """응답에 실을 조정 결과. 시간표를 건드릴 경로가 아니었으면 `None` 이다."""
        if not adjusting or zone_id is None:
            return None
        if plan is None:
            return ScheduleAdjustResult(outcome="OFF_RUN", zone_id=zone_id)
        return ScheduleAdjustResult(
            outcome="APPLIED",
            zone_id=zone_id,
            setpoint_c=plan.after_c,
            group_id=group_id,
        )

    @staticmethod
    def _now_coordinate(now: datetime) -> tuple[int, time]:
        """지금 몇 요일 몇 시인가 — 시간표를 찾는 좌표.

        NOTE **여기가 KST 로 변환할 위치이고, 아직 변환하지 않는다.** `now` 는 UTC 라 이
        좌표도 UTC 의 요일·시각이다. 변환은 5분 틱이 생기는 축 3 의 일이고(그때 `ZoneInfo` 를
        쓰는 파일이 `store_schedule_service.py` 하나에서 늘어난다), 그날 고칠 위치가 이
        파일에서 한 곳이도록 좌표 계산을 이 helper 하나에 모아 뒀다.
        """
        return now.isoweekday(), now.time()
