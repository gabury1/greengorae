"""application · Usecase — 방금 조정한 구간과 **같은 값이던 다른 구간들**까지 함께 조정한다.

*"같은 온도인 다른 시간대도 같이 바꿀까요?"* 에 사장님이 예 를 누른 자리다. 본죽 평일이
월~금 모두 `07:00 → 23` 과 `16:00 → 23` 을 드는 모양이라, 화요일 점심에 누른 한 번의
조정이 그 요일 한 칸만 고치면 나머지 아홉 칸은 그대로 남는다 — 다음 날 같은 불만이 다시 온다.

**자동으로 안 번진다.** 확장은 이 창구를 부르는 요청 하나가 있어야 일어나고, 그 요청이 곧
승인이다. 피드백 접수 경로(`CreateFeedbackUsecase`)가 스스로 이것을 부르지 않는 이유가
그것이다 — 사장님이 예상 못 한 시간대가 조용히 움직이면 *"내가 안 건드린 값이 바뀌어
있다"* 가 되고, 이 제품의 병이 정확히 *"왜 이렇게 됐는지 설명 못 함"* 이다.

- **같은 `group_id` 로 묶어 기록한다.** 확장까지가 되돌리기 한 건이라(스펙 §3.2 —
  *"확장까지 한 건이면 묶음째"*), 새 묶음을 만들면 되돌리기가 확장분만 무르고 원래 조정은
  그대로 남는다. 까닭은 `FEEDBACK_EXPAND` 로 갈라 적어 *"내가 누른 데는 어디고 같이 번진
  데는 어디냐"* 를 이력에서 읽게 한다.
- **쿨다운을 재지 않는다.** 승인 탭은 피드백 직후에 오고, 그 둘 사이에 기다림을 요구하면
  화면이 물어보자마자 429 를 내는 창구가 된다. 쿨다운이 막는 것은 *"에어컨이 반응하기 전에
  또 조정하는 것"* 인데 확장은 새 조정이 아니라 **같은 조정의 적용 범위**다.
- **하드리밋은 잰다.** 값 자체는 이미 저장된 값이라 오늘 걸릴 일이 없지만, 재는 자리를
  빼면 안전 범위의 소유자가 경로마다 갈린다(R10 — 판정은 도메인이 진다).
- 값 규칙은 짓지 않는다 — *"같은 값이던 다른 구간"* 은 `feedback_guard_service.
  expandable_runs`, *"조정 전 모양"* 은 `zone_schedule_change_service.switches_before`
  가 낸다. 이 파일이 하는 일은 순서를 짜고 거절을 채널 어휘로 옮기는 것이다.
- **읽기는 경계 밖, 쓰기는 경계 안이다.** 판정 재료를 `with` 앞에서 전부 읽어 값만 들고
  들어가고(UnitOfWork 포트 docstring 의 규약), 시간표 통짜 교체와 이력 한 묶음을 한
  트랜잭션으로 묶는다.

## 왜 피드백 id 와 묶음 id 를 둘 다 받나

경로가 가리키는 자원은 **접수된 피드백**이고(그것이 승인의 주어다), 무엇을 확장할지는
**그 피드백이 남긴 이력 묶음**이 정한다. 묶음 id 를 본문으로 받는 것은 접수증이 그 값을
이미 실어 줬기 때문이고(`ScheduleAdjustResult.group_id`), 그래야 *"방금 그 조정"* 이 화면이
본 그 조정으로 못박힌다 — *"그 존의 마지막 묶음"* 으로 찾으면 물어보는 사이에 다른 변경이
저장됐을 때 사장님이 승인한 적 없는 조정이 번진다.
"""

import logging
from datetime import datetime
from typing import Callable
from uuid import UUID

from pydantic import BaseModel, ConfigDict, ValidationError
from uuid6 import uuid7

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.result.zone_schedule_result import ZoneScheduleEntryResult
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from app.core.domain.services.zone import (
    feedback_guard_service,
    zone_schedule_change_service,
)
from app.core.ports.repositories.feedback_repository import FeedbackRepository
from app.core.ports.repositories.zone_schedule_change_repository import (
    ZoneScheduleChangeRepository,
)
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository
from app.core.ports.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)


class FeedbackExpandResult(BaseModel):
    """`ExpandFeedbackUsecase.execute` 의 반환 — 함께 조정된 구간들.

    **Result 는 usecase 파일 안이 자리다**(`ZoneOperationModeResult` 와 같은 규약). 이 모양을
    읽는 것은 이 창구의 라우터 하나뿐이다.

    원래 조정(사장님이 직접 누른 구간)은 안 싣는다 — 그것은 피드백 접수증이 이미 말했고,
    여기서 다시 실으면 화면이 같은 사실을 두 곳에서 배운다.
    """

    model_config = ConfigDict(frozen=True)

    zone_id: UUID  # 번진 대상 존. 원래 조정과 같은 존이다
    # 되돌리기 손잡이. **원래 조정과 같은 값**이라, 이 탭 뒤에도 되돌리기는 한 건이다.
    group_id: UUID
    setpoint_c: int  # 함께 저장된 설정 온도. 원래 조정이 정한 값 그대로다
    # 함께 조정된 전환점들, 좌표 오름차순. 조회·저장 응답과 같은 전환점 모양이라 화면이
    # 시간표와 대조할 수 있다.
    entries: list[ZoneScheduleEntryResult] = []


class _ExpandPlan(BaseModel):
    """번지기로 정해진 구간들 — **아직 아무것도 저장되지 않았다.**

    가드를 전부 통과한 뒤에야 세워진다. 이것이 서 있다는 사실이 곧 *"쓰기만 남았다"* 라,
    트랜잭션 안에서 판정이 한 번 더 도는 자리가 없다(`_AdjustPlan` 과 같은 모양).
    """

    model_config = ConfigDict(frozen=True)

    store_id: UUID  # 매장 경계. 교체 슬롯이 이 값으로 `zones` 조인 술어를 건다
    zone_id: UUID  # 번질 존. **경계가 정한 값**이지 이력 행이 든 값이 아니다
    targets: list[ZoneSchedule]  # 함께 조정할 전환점들(조정 전 값) — 이력의 `before_c` 가 여기서 나온다
    # `targets` 와 좌표가 1:1 대응하는 조정 후 전환점들 — 이미 만들어져 있다는 사실 자체가
    # 범위 검증을 통과했다는 증거다(생성자가 그 검증을 진다, `ZoneSchedule` 모듈 docstring).
    after_targets: list[ZoneSchedule]
    schedules: list[ZoneSchedule]  # 그 존의 전환점 전량 — 통짜 교체라 전부 다시 저장한다


class ExpandFeedbackUsecase:
    """방금 조정한 구간과 같은 값이던 다른 구간들까지, 명시 승인으로 함께 조정한다."""

    def __init__(
        self,
        feedback_repository: FeedbackRepository,
        zone_schedule_repository: ZoneScheduleRepository,
        zone_schedule_change_repository: ZoneScheduleChangeRepository,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.feedback_repository = feedback_repository
        self.zone_schedule_repository = zone_schedule_repository
        self.zone_schedule_change_repository = zone_schedule_change_repository
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(
        self,
        *,
        session: MobileSession,
        feedback_id: UUID,
        group_id: UUID,
    ) -> FeedbackExpandResult:
        """그 조정과 같은 값이던 다른 구간들을 같은 값으로 조정한다.

        1. 승인의 주어를 확인한다 — 그 피드백이 이 매장 것인가, 그 묶음이 그 피드백의
           존 것인가. 어느 쪽이 아니든 404 하나로 접는다(경계 밖 id 의 실재 여부를
           가르지 않는다).
        2. 확장할 수 있는 묶음인지 본다 — **그 존의 마지막 묶음**이어야 하고, 피드백이
           조정한 묶음이어야 하고, 이미 확장된 묶음이면 안 된다. 여기서 걸린 요청은 아무것도
           안 남긴다.
        3. 번질 구간을 고른다. **조정 전 모양** 위에서 *"같은 값"* 을 묻는다 — 지금
           목록에서 물으면 이미 조정된 그 구간만 새 값을 들고 있어 형제가 안 잡힌다.
        4. 한 트랜잭션으로 저장한다 — 시간표 통짜 교체와 이력 한 묶음. 이력은 **원래 조정과
           같은 `group_id`** 를 들고 까닭만 `FEEDBACK_EXPAND` 로 갈린다.
        5. 무엇이 번졌는지 audit 로그로 남긴다 — 저장 뒤여야 "번졌다" 가 거짓이 안 된다.

        Args:
            session: 모바일 세션. 매장·회원 귀속은 여기 담긴 값으로만 정해진다.
            feedback_id: 승인의 주어인 피드백. 접수증이 준 `feedback_id` 다.
            group_id: 그 피드백이 남긴 이력 묶음. 접수증의 `schedule.group_id` 다.

        Returns:
            함께 조정된 전환점들과 그 값. 되돌리기 손잡이는 원래 조정과 같은 `group_id` 다.

        Raises:
            AppException: 피드백·묶음이 없거나 서로의 것이 아니면
                ZONE_SCHEDULE_EXPAND_NOT_FOUND(404), 확장할 상태가 아니면
                ZONE_SCHEDULE_EXPAND_UNAVAILABLE(409), 조정 후 값이 안전 범위 밖이면
                ZONE_SCHEDULE_LIMIT_REACHED(409).
        """
        now = self.clock()
        store_id = UUID(session.store_id)
        member_id = UUID(session.member_id)

        # 1·2·3 읽기와 판정만 있고 쓰기가 없다 — 거절이 여기서 나야 이력이 안 더러워진다.
        plan = self._plan_expand(store_id=store_id, feedback_id=feedback_id, group_id=group_id)

        # 4 시간표와 이력을 한 경계 안에서 저장한다.
        with self.unit_of_work:
            saved = self._apply_expand(plan, member_id=member_id, group_id=group_id, now=now)

        # 5 감사. 저장 성공 뒤다 — 번진 좌표가 여기 안 실리면 되짚을 자리가 이력 표뿐이다.
        logger.info(
            "피드백 확장 적용",
            extra={
                "_obs": {
                    "event": "zone_schedule_feedback_expanded",
                    "log_group": "audit",
                    "payload": {
                        "member_id": session.member_id,
                        "store_id": session.store_id,
                        "zone_id": str(plan.zone_id),
                        "feedback_id": str(feedback_id),
                        "group_id": str(group_id),
                        # 대상 전부가 같은 값을 공유한다(모듈 docstring) — 아무 하나에서 읽으면 된다.
                        "setpoint_c": plan.after_targets[0].setpoint_c,
                        "expanded_count": len(plan.targets),
                    },
                }
            },
        )
        return FeedbackExpandResult(
            zone_id=plan.zone_id,
            group_id=group_id,
            setpoint_c=plan.after_targets[0].setpoint_c,
            entries=[ZoneScheduleEntryResult.of(schedule) for schedule in saved],
        )

    def _plan_expand(self, *, store_id: UUID, feedback_id: UUID, group_id: UUID) -> _ExpandPlan:
        """번질 구간을 고르고, 못 번지는 이유를 채널 어휘로 접는다. **아무것도 안 쓴다.**

        `None` 을 안 낸다 — 확장은 *"번질 것이 없어도 접수는 된다"* 가 아니라 **그 자체가
        요청**이라, 대상이 0이면 성공이 아니라 거절이다(피드백 접수의 `OFF_RUN` 과 갈리는
        자리다: 저쪽은 접수라는 다른 일이 함께 있었다).

        NOTE **판정 차례는 귀속 → 최신 묶음 → 묶음의 내용이다.** 되돌리기와 같은 차례이며
        (`RevertScheduleChangeUsecase._plan_revert`), 최신 묶음 판정이 내용 판정보다 앞서는
        것은 그것이 *"이 묶음을 아직 손댈 수 있나"* 라서다 — 손댈 수 없는 묶음을 두고
        *"이미 확장됐다"* · *"피드백이 조정한 것이 아니다"* 를 먼저 말하면 사장님이 할 수 있는
        행동이 아닌 것을 설명하게 된다.

        Raises:
            AppException: 위 `execute` 의 Raises 그대로.
        """
        feedback = self.feedback_repository.find(store_id=store_id, feedback_id=feedback_id)
        changes = self.zone_schedule_change_repository.find_by_group(store_id=store_id, group_id=group_id)
        # 셋을 한 코드로 겸한다 — 없는 피드백 · 존 없이 접수된 피드백 · 남의 묶음.
        # 가르면 남의 매장 id 를 넣어 보는 것만으로 실재 여부가 샌다(에러코드 주석).
        zone_id = feedback.zone_id if feedback is not None else None
        if zone_id is None or not changes or any(change.zone_id != zone_id for change in changes):
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_EXPAND_NOT_FOUND)

        # **그 존의 마지막 묶음만 번진다.** 되돌리기가 쓰는 술어 그대로다 — 확장은 옛 묶음에
        # 새 행을 얹어 그 묶음을 다시 최신으로 만들므로, 여기서 안 재면 그 사이에 저장된 조정이
        # 되돌리기 한 번에 조용히 사라진다. 이미 되돌린 묶음도 같은 판정에 걸린다 — 그때는
        # `REVERT` 묶음이 그 위에 저장돼 있고, 무른 값을 형제 구간에 되살리는 일이 곧 확장이다.
        latest = self.zone_schedule_change_repository.find_latest_group(zone_id=zone_id)
        if not latest or latest[0].group_id != group_id:
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE,
                detail="이미 되돌렸거나 그 뒤에 시간표가 바뀌었습니다",
            )

        origin = self._origin_of(changes)
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)

        # **조정 전 모양** 위에서 묻는다(모듈 docstring). 지금 목록에서 물으면 이미 조정된
        # 그 구간만 새 값을 들어 형제가 하나도 안 잡힌다.
        before = zone_schedule_change_service.switches_before(zone_id, schedules, changes)
        targets = feedback_guard_service.expandable_runs(before, origin.iso_weekday, origin.at)
        if not targets:
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE,
                detail="같은 온도이던 다른 시간대가 없습니다",
            )

        after_c = origin.after_c
        if after_c is None:
            # 끄기로 조정한 것은 번질 값이 없다 — 같은 `None` 을 든 구간을 함께 집으면
            # *"안 켜는 시간대를 한꺼번에 끄자"* 가 되어 승인의 뜻을 넘는다.
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE,
                detail="끄기로 바뀐 구간은 함께 바꿀 수 없습니다",
            )
        # 범위 검증은 여기서 다시 하지 않는다 — `ZoneSchedule` 생성자가 그 규칙의 유일한
        # 소유자다(`feedback_guard_service` 모듈 docstring). 대상마다 조정 후 전환점을
        # 미리 만들어 그 검증에 걸리게 하고, 실패하면 pydantic 의 에러를 채널 어휘(409)로
        # 옮긴다 — `after_c` 값은 대상 전부가 공유하므로 검증 결과도 전부 같다.
        try:
            after_targets = [
                ZoneSchedule(
                    zone_id=zone_id, iso_weekday=target.iso_weekday, at=target.at, setpoint_c=after_c
                )
                for target in targets
            ]
        except ValidationError as error:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_LIMIT_REACHED, detail=str(error)) from error

        return _ExpandPlan(
            store_id=store_id,
            zone_id=zone_id,
            targets=targets,
            after_targets=after_targets,
            schedules=schedules,
        )

    @staticmethod
    def _origin_of(changes: list[ZoneScheduleChange]) -> ZoneScheduleChange:
        """그 묶음에서 **사장님이 직접 지목한 조정** 한 줄을 고른다.

        확장이 붙어도 묶음 안에서 `FEEDBACK` 은 하나다 — 그것이 까닭을 `FEEDBACK` 과
        `FEEDBACK_EXPAND` 로 가른 이유다(어휘 docstring).

        Raises:
            AppException: 이미 확장된 묶음이거나(그러면 같은 좌표가 두 번 조정된다) 애초에
                피드백이 조정한 묶음이 아니면 ZONE_SCHEDULE_EXPAND_UNAVAILABLE.
        """
        if any(change.cause is ScheduleChangeCause.FEEDBACK_EXPAND for change in changes):
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE,
                detail="이미 다른 시간대까지 함께 바꾼 조정입니다",
            )
        origin = next((change for change in changes if change.cause is ScheduleChangeCause.FEEDBACK), None)
        if origin is None:
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE,
                detail="더워요·추워요가 조정한 묶음이 아닙니다",
            )
        return origin

    def _apply_expand(
        self,
        plan: _ExpandPlan,
        *,
        member_id: UUID,
        group_id: UUID,
        now: datetime,
    ) -> list[ZoneSchedule]:
        """번진 값을 저장하고 그 조정들을 이력으로 남긴다. **경계 안에서만 부른다.**

        저장은 통짜 교체라(D6) 그 존의 전환점 전량을 다시 넣는다 — 읽어 둔 목록에서 번질
        좌표들만 `plan.after_targets`(이미 판정 단계에서 검증까지 끝난 전환점들)로 갈아
        끼운 것이 새 목록이다. 여기서 새로 만들지 않는다.

        Returns:
            번진 전환점들 — 저장소가 되돌려준 목록에서 골라 낸 것이다.

        Raises:
            AppException: 판정과 여기 사이에 존이 사라졌으면
                ZONE_SCHEDULE_EXPAND_NOT_FOUND — 경계가 롤백하므로 남는 것도 없다.
        """
        after_by_coordinate = {(after.iso_weekday, after.at): after for after in plan.after_targets}
        replaced = [
            after_by_coordinate.get((schedule.iso_weekday, schedule.at), schedule)
            for schedule in plan.schedules
        ]

        saved = self.zone_schedule_repository.replace_all(
            store_id=plan.store_id, zone_id=plan.zone_id, schedules=replaced
        )
        if not saved:
            # 넣을 것이 있는데 아무것도 안 남았다 = 판정과 여기 사이에 존이 사라졌다.
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_EXPAND_NOT_FOUND)

        # 좌표는 **값 복사**다(FK 가 아니다). `group_id` 는 원래 조정 것을 그대로 든다 —
        # 되돌리기가 확장까지 한 번에 물러야 하기 때문이다. `targets`·`after_targets` 는
        # `_plan_expand` 가 같은 순서로 1:1 만들어 뒀으므로 `zip` 으로 짝짓는다.
        self.zone_schedule_change_repository.record(
            changes=[
                ZoneScheduleChange(
                    id=uuid7(),
                    group_id=group_id,
                    store_id=plan.store_id,
                    zone_id=plan.zone_id,
                    iso_weekday=target.iso_weekday,
                    at=target.at,
                    kind=ScheduleChangeKind.UPDATED,
                    before_c=target.setpoint_c,
                    after_c=after.setpoint_c,
                    cause=ScheduleChangeCause.FEEDBACK_EXPAND,
                    actor_member_id=member_id,
                    created_at=now,
                )
                for target, after in zip(plan.targets, plan.after_targets, strict=True)
            ]
        )
        return [schedule for schedule in saved if (schedule.iso_weekday, schedule.at) in after_by_coordinate]
