"""application · Usecase — 방금 조정한 구간과 **같은 값이던 다른 구간들**까지 함께 조정한다.

*"같은 온도인 다른 시간대도 같이 바꿀까요?"* 에 사장님이 예 를 누른 자리다. 본죽 평일이
월~금 모두 `07:00 → 23` 과 `16:00 → 23` 을 드는 모양이라, 화요일 점심에 누른 한 번의 조정이
그 요일에 남은 칸만 고치면 나머지 아홉 칸은 그대로 남는다 — 다음 날 같은 불만이 다시 온다.

**자동으로 안 번진다.** 확장은 이 창구를 부르는 요청 하나가 있어야 일어나고, 그 요청이 곧
승인이다. 피드백 접수 경로(`CreateFeedbackUsecase`)가 스스로 이것을 부르지 않는 이유가
그것이다 — 사장님이 예상 못 한 시간대가 조용히 움직이면 *"내가 안 건드린 값이 바뀌어
있다"* 가 되고, 이 제품의 병이 정확히 *"왜 이렇게 됐는지 설명 못 함"* 이다.

- **같은 `group_id` 로 묶어 기록한다.** 사장님이 한 번 승인한 것이 한 건이라, 새 묶음을
  만들면 추적 화면이 *"내가 누른 조정"* 과 *"그 승인으로 번진 것"* 을 두 줄기로 그린다.
  까닭은 `FEEDBACK_EXPAND` 로 갈라 적어 그 한 줄기 **안에서** *"내가 누른 데는 어디고
  같이 번진 데는 어디냐"* 를 읽게 한다.
- **쿨다운을 재지 않는다.** 승인 탭은 피드백 직후에 오고, 그 둘 사이에 기다림을 요구하면
  화면이 물어보자마자 429 를 내는 창구가 된다. 쿨다운이 막는 것은 *"에어컨이 반응하기 전에
  또 조정하는 것"* 인데 확장은 새 조정이 아니라 **같은 조정의 적용 범위**다.
- **하드리밋은 잰다.** 값 자체는 이미 저장된 값이라 오늘 걸릴 일이 없지만, 재는 자리를
  빼면 안전 범위의 소유자가 경로마다 갈린다(R10 — 판정은 도메인이 진다).
- 값 규칙은 짓지 않는다 — *"같은 값이던 다른 구간"* 은 `feedback_guard_service.
  expandable_runs` 가 낸다. **그 기준값은 이력 행의 `before_c`**(조정 전 값)이고, 지금
  목록에서 읽으면 조정 후 값이라 형제가 하나도 안 잡힌다. 이 파일이 하는 일은 순서를 짜고
  거절을 채널 어휘로 옮기는 것이다.
- **고르는 것은 경계 밖, 확정은 존 락 안이다.** 번질 대상을 고르는 읽기는 `with` 앞이지만,
  그 목록은 고르는 사이에 이미 낡을 수 있다 — 존 락을 잡는 것은 `UnitOfWork` 가 아니라
  저장소 쓰기 슬롯의 첫 단계이고(어댑터 `_lock_zone`), 그 락이 잡은 행을 손에 쥐는 자리는
  `update` 의 콜백 하나뿐이다. 그래서 **대상마다 락 안에서 다시 묻는다**: 이 칸이 아직
  사장님이 승인한 그 값(`origin.before_c`)을 들고 있나. 아니면 그 요청은 통째로 접힌다 —
  안 물으면 운영자가 방금 26 으로 고친 칸을 *"23이던 데를 24로"* 라는 승인이 덮는다.
  묶음이 아직 마지막인가도 같은 자리에서 한 번 더 묻는다(첫 대상의 콜백에서 — 락은 그때
  잡혀 커밋까지 유지된다).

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

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.result.zone_schedule_result import ZoneScheduleEntryResult
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import Coordinate, ZoneScheduleChange
from app.core.domain.services.zone.zone_schedule_write_service import (
    ZoneScheduleWriteService,
)
from app.core.domain.services.zone.feedback_guard_service import FeedbackGuardService
from app.core.ports.repositories.feedback_repository import FeedbackRepository
from app.core.ports.repositories.zone_schedule_change_repository import (
    ZoneScheduleChangeRepository,
)
from app.core.ports.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)


def _coordinate_of(change: ZoneScheduleChange) -> Coordinate:
    """이력 한 줄이 가리키는 좌표 — 두 벌 중 **있는 쪽**을 센다.

    생성 줄은 `before` 가, 삭제 줄은 `after` 가 비어 있다. 한쪽만 보면 그 갈래가 빈 값으로
    몰려 차례가 좌표 순이 아니게 된다 — 저장소가 정렬에 쓰는 `coalesce(after, before)` 와
    같은 규약이다. 엔티티 검증기가 둘 다 빈 행을 막으므로 `None` 은 안 나온다.
    """
    coordinate = change.after_coordinate or change.before_coordinate
    assert coordinate is not None  # 엔티티 검증기가 보장한다
    return coordinate


class FeedbackExpandResult(BaseModel):
    """`ExpandFeedbackUsecase.execute` 의 반환 — 함께 조정된 구간들.

    **Result 는 usecase 파일 안이 자리다**(`ZoneOperationModeResult` 와 같은 규약). 이 모양을
    읽는 것은 이 창구의 라우터 하나뿐이다.

    원래 조정(사장님이 직접 누른 구간)은 안 싣는다 — 그것은 피드백 접수증이 이미 말했고,
    여기서 다시 실으면 화면이 같은 사실을 두 곳에서 배운다.
    """

    model_config = ConfigDict(frozen=True)

    zone_id: UUID  # 번진 대상 존. 원래 조정과 같은 존이다
    # 이력 묶음. **원래 조정과 같은 값**이라, 이 탭 뒤에도 추적 화면에는 한 줄기다.
    group_id: UUID
    setpoint_c: int  # 함께 저장된 설정 온도. 원래 조정이 정한 값 그대로다
    # 함께 조정된 전환점들, 좌표 오름차순. 조회·저장 응답과 같은 전환점 모양이라 화면이
    # 시간표와 대조할 수 있다.
    entries: list[ZoneScheduleEntryResult] = []


class _ExpandPlan(BaseModel):
    """번지기로 **고른** 구간들 — 아직 아무것도 저장되지 않았고, 확정도 아니다.

    이것이 서 있다는 사실이 말하는 것은 *"경계 밖에서 물을 수 있는 것은 다 물었다"* 까지다.
    대상 하나하나가 아직 그 값을 들고 있는지는 존 락 뒤라야 답이 서므로, 저장 슬롯의 콜백이
    거기서 한 번 더 묻는다(`_expand_under_lock`).
    """

    model_config = ConfigDict(frozen=True)

    store_id: UUID  # 매장 경계. 교체 슬롯이 이 값으로 `zones` 조인 술어를 건다
    zone_id: UUID  # 번질 존. **경계가 정한 값**이지 이력 행이 든 값이 아니다
    # 승인의 기준값 — 이력 행의 `before_c`(조정 전 값)다. 락 안에서 대상이 아직 이 값인지
    # 묻는 잣대이고, 그것이 곧 *"사장님이 본 시간표"* 의 정의다.
    base_c: int
    targets: list[ZoneSchedule]  # 함께 조정할 전환점들(조정 전 값) — 이력의 `before_c` 가 여기서 나온다
    # `targets` 와 좌표가 1:1 대응하는 조정 후 전환점들 — 이미 만들어져 있다는 사실 자체가
    # 범위 검증을 통과했다는 증거다(생성자가 그 검증을 진다, `ZoneSchedule` 모듈 docstring).
    after_targets: list[ZoneSchedule]


class ExpandFeedbackUsecase:
    """방금 조정한 구간과 같은 값이던 다른 구간들까지, 명시 승인으로 함께 조정한다."""

    def __init__(
        self,
        feedback_repository: FeedbackRepository,
        zone_schedule_change_repository: ZoneScheduleChangeRepository,
        feedback_guard_service: FeedbackGuardService,
        zone_schedule_write_service: ZoneScheduleWriteService,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.feedback_repository = feedback_repository
        self.zone_schedule_change_repository = zone_schedule_change_repository
        self.feedback_guard_service = feedback_guard_service
        self.zone_schedule_write_service = zone_schedule_write_service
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
        3. 번질 구간을 고른다. 기준값은 **이력 행의 `before_c`**(조정 전 값)다 — 지금
           목록에서 그 구간의 값을 읽으면 조정 후 값이라 형제가 하나도 안 잡힌다.
        4. 한 트랜잭션으로 저장한다 — 대상마다 전환점 하나와 이력 한 줄. 이력은 **원래
           조정과 같은 `group_id`** 를 들고 까닭만 `FEEDBACK_EXPAND` 로 갈린다.
        5. 무엇이 번졌는지 audit 로그로 남긴다 — 저장 뒤여야 "번졌다" 가 거짓이 안 된다.

        Args:
            session: 모바일 세션. 매장·회원 귀속은 여기 담긴 값으로만 정해진다.
            feedback_id: 승인의 주어인 피드백. 접수증이 준 `feedback_id` 다.
            group_id: 그 피드백이 남긴 이력 묶음. 접수증의 `schedule.group_id` 다.

        Returns:
            함께 조정된 전환점들과 그 값. 묶음은 원래 조정과 같은 `group_id` 다.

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

        NOTE **판정 차례는 귀속 → 최신 묶음 → 묶음의 내용이다.** 최신 묶음 판정이 내용
        판정보다 앞서는 것은 그것이 *"이 묶음을 아직 손댈 수 있나"* 라서다 — 손댈 수 없는 묶음을 두고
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

        # **그 존의 마지막 묶음만 번진다.** 확장은 옛 묶음에 새 행을 얹어 그 묶음을 다시
        # 최신으로 만드므로, 여기서 안 재면 그 사이에 저장된 조정이 추적 목록에서 순서를
        # 잃는다 — 나중에 저장된 것보다 옛 묶음이 더 최신으로 읽힌다. 무엇보다 사장님이
        # 승인한 것은 **그 조정 직후의 시간표**이고, 그 뒤로 값이 또 바뀌었으면 지금 번지는
        # 값은 사장님이 본 적 없는 값이다.
        #
        # NOTE 여기서 재는 것은 **값싼 선거절**이고 정본은 존 락 뒤다(`_expand_under_lock`).
        # 이 자리를 남겨 두는 이유는 판정 차례다 — 아래 NOTE 대로 최신 묶음이 묶음의 내용보다
        # 먼저 답해야 하는데, 락은 첫 쓰기가 잡으므로 그때는 이미 내용 판정이 끝난 뒤다.
        self._ensure_latest_group(zone_id=zone_id, group_id=group_id)

        origin = self._origin_of(changes)
        origin_coordinate = origin.after_coordinate
        if origin_coordinate is None:
            # 피드백이 전환점을 지운 적은 없다 — 그런 묶음이 왔다면 확장할 대상이 아니다.
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE,
                detail="더워요·추워요가 조정한 묶음이 아닙니다",
            )
        # **기준은 조정 전 값**(`origin.before_c`)이다. 지금 시간표에서 그 구간의 값을 읽으면
        # 조정 후 값이 나오고 형제 구간들은 아직 옛 값이라 하나도 안 잡힌다 — 이전 모양을
        # 통째로 재구성할 필요는 없다. 누른 좌표가 무엇이던 값인지를 이력이 든다.
        runs = self.feedback_guard_service.expandable_runs(
            store_id=store_id, zone_id=zone_id, setpoint_c=origin.before_c, origin=origin_coordinate
        )
        # **이 묶음이 이미 조정한 좌표는 다시 안 민다.** 한 번 누름이 누른 좌표와 그 요일에
        # 남은 전환점을 각자 제 값에서 한 걸음씩 옮기므로, 그중에 옮긴 결과가 마침 기준값과
        # 같아진 칸이 있을 수 있다(22 이던 칸이 23 이 됐는데 기준이 23 이다). 그 칸까지 함께
        # 밀면 같은 승인 하나로 한 좌표가 두 걸음 움직인다 — 사장님이 본 시간표에서 그 칸은
        # 기준값이던 적이 없다. `expandable_runs` 는 누른 좌표 하나만 빼므로 여기서 건다.
        moved = {_coordinate_of(change) for change in changes}
        targets = [run for run in runs if (run.iso_weekday, run.at) not in moved]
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
            base_c=origin.before_c,
            targets=targets,
            after_targets=after_targets,
        )

    def _ensure_latest_group(self, *, zone_id: UUID, group_id: UUID) -> None:
        """그 묶음이 아직 **그 존의 마지막**인가. 아니면 409 로 접는다.

        두 곳에서 부른다 — 경계 밖의 선거절과 존 락 뒤의 되물음(`_expand_under_lock`). 술어를
        한 곳에 둔 것은 둘이 갈리면 *"밖에서는 되는데 안에서 거절"* 이 원인 없는 실패로
        보이기 때문이다.

        Raises:
            AppException: 그 뒤로 시간표가 또 바뀌었으면 ZONE_SCHEDULE_EXPAND_UNAVAILABLE.
        """
        latest = self.zone_schedule_change_repository.find_latest_group(zone_id=zone_id)
        if not latest or latest[0].group_id != group_id:
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE,
                detail="그 뒤에 시간표가 또 바뀌었습니다",
            )

    @staticmethod
    def _origin_of(changes: list[ZoneScheduleChange]) -> ZoneScheduleChange:
        """그 묶음에서 **사장님이 누른 좌표** 한 줄을 고른다.

        한 번 누름이 누른 좌표와 그 요일에 남은 전환점을 함께 조정하므로 묶음 안의
        `FEEDBACK` 은 여럿이다. 그중 누른 것은 **좌표가 가장 이른 줄**이다 — 나머지는 전부
        같은 요일에서 그 시각 **뒤**에 오는 전환점이라(`ZoneScheduleService.switches_after`)
        더 이를 수 없다. 까닭이 `FEEDBACK` 과 `FEEDBACK_EXPAND` 로 갈린 것은 *"내가 누른
        데"* 와 *"같이 번진 데"* 를 가르는 축이지, 누른 줄 하나를 짚어 주지는 않는다.

        **차례를 저장소 정렬에 기대지 않는다.** 그 정렬(`find_by_group` 의 좌표 오름차순)이
        지금은 같은 답을 내지만, 이 창구가 고르는 것은 *"목록의 첫 줄"* 이 아니라 *"누른
        좌표"* 라 잣대를 여기 적어 둔다.

        Raises:
            AppException: 이미 확장된 묶음이거나(그러면 같은 좌표가 두 번 조정된다) 애초에
                피드백이 조정한 묶음이 아니면 ZONE_SCHEDULE_EXPAND_UNAVAILABLE.
        """
        if any(change.cause is ScheduleChangeCause.FEEDBACK_EXPAND for change in changes):
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE,
                detail="이미 다른 시간대까지 함께 바꾼 조정입니다",
            )
        pressed = [change for change in changes if change.cause is ScheduleChangeCause.FEEDBACK]
        if not pressed:
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE,
                detail="더워요·추워요가 조정한 묶음이 아닙니다",
            )
        return min(pressed, key=_coordinate_of)

    def _apply_expand(
        self,
        plan: _ExpandPlan,
        *,
        member_id: UUID,
        group_id: UUID,
        now: datetime,
    ) -> list[ZoneSchedule]:
        """번진 값을 저장하고 그 조정들을 이력으로 남긴다. **경계 안에서만 부른다.**

        대상 하나가 한 번의 변경이고, 편집마다 시간표와 이력이 한 덩어리로 저장된다
        (`ZoneScheduleWriteService`). 편집들이 **서로에게도** 한 덩어리인 것은 이 메서드를
        감싼 창구의 경계가 진다 — 안쪽 경계는 그것에 합류한다(UnitOfWork 포트 docstring).

        `group_id` 는 원래 조정 것을 그대로 든다 — 한 번의 승인이 추적 화면에서 한 줄기다.
        까닭만 `FEEDBACK_EXPAND` 로 갈라 *"내가 누른 데는 어디고 같이 번진 데는 어디냐"* 를
        이력에서 읽게 한다.

        `targets`·`after_targets` 는 `_plan_expand` 가 같은 순서로 1:1 만들어 뒀다.

        **되물음은 첫 대상에서 한 번이다**(`ask_latest`). 존 락은 첫 편집의 첫 단계가 잡고
        커밋까지 쥐므로, 그 뒤의 대상들은 이미 같은 락 안이다 — 대상마다 다시 물으면 그때는
        이 트랜잭션이 방금 남긴 이력 행이 보여 자기 묶음을 자기가 확인하는 꼴이 된다.

        Returns:
            번진 전환점들 — 저장소가 되돌려준 것이다.

        Raises:
            AppException: 판정과 여기 사이에 존이나 그 전환점이 사라졌으면
                ZONE_SCHEDULE_EXPAND_NOT_FOUND, 락 안에서 값이 이미 달라졌거나 그 묶음이 더는
                마지막이 아니면 ZONE_SCHEDULE_EXPAND_UNAVAILABLE — 경계가 롤백하므로 남는
                것도 없다.
        """
        saved: list[ZoneSchedule] = []
        for index, (target, after) in enumerate(zip(plan.targets, plan.after_targets, strict=True)):
            updated = self.zone_schedule_write_service.update(
                store_id=plan.store_id,
                zone_id=plan.zone_id,
                iso_weekday=target.iso_weekday,
                at=target.at,
                mutate=lambda schedule, value=after.setpoint_c, first=index == 0: self._expand_under_lock(
                    schedule, plan=plan, group_id=group_id, after_c=value, ask_latest=first
                ),
                group_id=group_id,
                cause=ScheduleChangeCause.FEEDBACK_EXPAND,
                actor_member_id=member_id,
                now=now,
            )
            if updated is None:
                raise AppException(ZoneErrorCode.ZONE_SCHEDULE_EXPAND_NOT_FOUND)
            saved.append(updated)
        return saved

    def _expand_under_lock(
        self,
        schedule: ZoneSchedule,
        *,
        plan: _ExpandPlan,
        group_id: UUID,
        after_c: int | None,
        ask_latest: bool,
    ) -> None:
        """**존 락 안이다.** 이 칸이 아직 승인된 그 칸인지 묻고, 맞으면 값을 옮긴다.

        저장소가 대상 행을 잠근 뒤에만 불리고(`ZoneScheduleRepository.update` 의 3단계),
        여기서 예외가 나가면 그 UPDATE 는 발행되지 않는다. **이 레포에서 존 락 뒤에 서는
        자리가 콜백 하나뿐이라** 확장의 되물음도 여기 있다.

        - **묶음이 아직 마지막인가**(첫 대상에서만). 밖에서 이미 물었지만 그 답은 락 앞이라
          그 뒤에 저장된 것을 못 본다.
        - **이 칸이 아직 기준값을 들고 있나.** 사장님이 승인한 것은 *"23이던 데를 24로"* 다.
          그 사이에 운영자가 26 으로 고쳤으면 26 이던 칸이 24 로 내려가는 것이고, 그것은
          승인의 뜻 밖이다. 대상 선정 자체는 락 밖이지만, **고르는 것과 덮는 것 사이를 이
          물음이 닫는다.**

        NOTE **락 뒤에 새로 생긴 형제는 안 잡는다.** 그 칸은 사장님이 본 목록에 없었으므로
        승인의 범위 밖이고, 빠지는 쪽이 덮는 쪽보다 안전하다.

        Raises:
            AppException: 그 뒤에 시간표가 또 바뀌었으면 ZONE_SCHEDULE_EXPAND_UNAVAILABLE.
        """
        if ask_latest:
            self._ensure_latest_group(zone_id=plan.zone_id, group_id=group_id)
        if schedule.setpoint_c != plan.base_c:
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_EXPAND_UNAVAILABLE,
                detail="그 뒤에 시간표가 또 바뀌었습니다",
            )
        schedule.setpoint_c = after_c
