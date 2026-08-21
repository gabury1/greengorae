"""application · Usecase — 마지막 시간표 변경 묶음을 **묶음째** 원래 값으로 되돌린다.

되돌리기 1탭이다. 오조작을 막는 세트의 본체가 이것이고(하드리밋·쿨다운은 보조),
피드백 일일 상한을 빼기로 한 근거도 *"되돌리기가 살아 있으면 상한은 사장님을 막기만
한다"* 였다(D8). 그래서 이 창구가 안 도는 것은 그 결정을 무르는 일이다.

- **묶음째다.** 확장을 쓰면 전환점 여럿이 한 `group_id` 로 함께 밀리는데(스펙 §3.2 —
  *"확장까지 한 건이면 묶음째"*), 그중 한 줄만 무르면 나머지가 밀린 채 남아 사장님이
  화면에서 본 *"한 번의 조작"* 과 되돌아간 범위가 어긋난다.
- **`kind` 를 보고 동작이 갈린다** — `UPDATED` 면 `before_c` 로, `CREATED` 면 그 좌표를
  지우고, `DELETED` 면 되세운다. 그 판정은 여기가 아니라 도메인이 진다
  (`zone_schedule_change_service.switches_before`).
- **원행을 지우지 않는다.** 무른 사실을 `REVERT` 묶음으로 **새로 쌓는다** — 지우면
  *"이건 이미 되돌렸다"* 는 상태를 가질 데가 없어져 같은 묶음이 두 번 물린다(어휘
  `ScheduleChangeCause.REVERT` 가 같은 문장을 적어 뒀다).
- **마지막 묶음만 무른다.** 그보다 앞선 묶음을 무는 것은 그 뒤의 변경을 조용히 덮는
  일이라 409 로 접는다. 이미 되돌린 묶음이 여기 걸리는 것은 부수 효과가 아니라 같은
  판정이다 — 되돌리기가 남긴 `REVERT` 묶음이 그 위에 앉아 있기 때문이다.
- **읽기는 경계 밖, 쓰기는 경계 안이다.** 판정 재료를 `with` 앞에서 전부 읽어 값만 들고
  들어가고, 시간표 통짜 교체와 `REVERT` 이력을 한 트랜잭션으로 묶는다. 갈리면 *"되돌렸는데
  되돌린 기록이 없다"* 가 생기고, 그때 그 묶음은 다시 되돌릴 수 있는 것처럼 보인다.
"""

import logging
from datetime import datetime
from typing import Callable
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.result.zone_schedule_result import ZoneScheduleResult
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from app.core.domain.services.zone import zone_schedule_change_service
from app.core.ports.repositories.zone_schedule_change_repository import (
    ZoneScheduleChangeRepository,
)
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository
from app.core.ports.unit_of_work import UnitOfWork

logger = logging.getLogger(__name__)


class ScheduleRevertResult(BaseModel):
    """`RevertScheduleChangeUsecase.execute` 의 반환 — 무른 뒤의 시간표.

    **Result 는 usecase 파일 안이 자리다**(`ZoneOperationModeResult` 와 같은 규약).

    되돌린 뒤 시간표 전량을 싣는다 — 무른 좌표만 실으면 화면이 나머지를 자기가 기억하는
    값으로 그리게 되고, 되돌리기는 여러 좌표를 한 번에 움직이므로 그 기억이 어긋나기 가장
    쉬운 자리다. 조회·저장 응답과 같은 봉투라 화면이 새 계약을 배우지 않는다.
    """

    model_config = ConfigDict(frozen=True)

    # 무른 묶음. 요청이 준 값 그대로이며, 이 값으로 다시 부르면 이제 409 다.
    reverted_group_id: UUID
    # **무른 사실을 남긴 새 묶음.** 이것이 곧 그 존의 마지막 묶음이라, 이 값을 다시
    # 되돌리면 원래 값으로 돌아간다(되돌리기의 되돌리기 — 정상 왕복이다).
    group_id: UUID
    schedule: ZoneScheduleResult  # 되돌린 뒤의 그 존 시간표 전량


class _RevertPlan(BaseModel):
    """무르기로 정해진 한 묶음 — **아직 아무것도 저장되지 않았다.**

    가드를 전부 통과한 뒤에야 세워진다(`_NudgePlan`·`_ExpandPlan` 과 같은 모양).
    """

    model_config = ConfigDict(frozen=True)

    store_id: UUID  # 매장 경계. 교체 슬롯이 이 값으로 `zones` 조인 술어를 건다
    zone_id: UUID  # 무를 존. 묶음의 행들이 전부 이 존 것임을 판정이 이미 봤다
    changes: list[ZoneScheduleChange]  # 무를 이력 묶음 전부
    restored: list[ZoneSchedule]  # 무르고 난 전환점 전량 — 통짜 교체라 이것이 곧 저장할 것


class RevertScheduleChangeUsecase:
    """마지막 시간표 변경 묶음을 묶음째 되돌리고, 무른 사실을 새 이력으로 쌓는다."""

    def __init__(
        self,
        zone_schedule_repository: ZoneScheduleRepository,
        zone_schedule_change_repository: ZoneScheduleChangeRepository,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.zone_schedule_repository = zone_schedule_repository
        self.zone_schedule_change_repository = zone_schedule_change_repository
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(
        self,
        *,
        session: MobileSession,
        group_id: UUID,
    ) -> ScheduleRevertResult:
        """그 묶음이 바꾼 것을 전부 원래 값으로 되돌린다.

        1. 묶음을 읽는다 — 없거나 남의 매장 것이면 404. 존 귀속이 풀린 묶음도 여기서
           접는다(되돌릴 시간표가 없다).
        2. **그 존의 마지막 묶음인지** 본다. 아니면 409 — 이미 되돌렸거나 그 뒤로 또
           바뀐 것이고, 둘 다 무르면 사이의 변경을 덮는다.
        3. 무르고 난 모양을 도메인이 세운다(`switches_before`). `kind` 셋이 각각 다른
           되짚기이고 그 판정은 이 층에 없다.
        4. 한 트랜잭션으로 앉힌다 — 시간표 통짜 교체와 `REVERT` 이력 한 묶음. **원행은
           안 지운다.**
        5. 무엇을 물렀는지 audit 로그로 남긴다 — 저장 뒤여야 "되돌렸다" 가 거짓이 안 된다.

        Args:
            session: 모바일 세션. 매장 경계는 여기 담긴 `store_id` 로만 걸린다.
            group_id: 무를 이력 묶음. 접수증·추적 목록이 실어 준 값이다.

        Returns:
            무른 묶음 id, 그 사실을 남긴 새 묶음 id, 되돌린 뒤의 시간표 전량.

        Raises:
            AppException: 묶음이 없거나 남의 매장 것이면 ZONE_SCHEDULE_CHANGE_NOT_FOUND(404),
                마지막 묶음이 아니면 ZONE_SCHEDULE_REVERT_STALE(409).
        """
        now = self.clock()
        store_id = UUID(session.store_id)
        member_id = UUID(session.member_id)

        # 1·2·3 읽기와 판정만 있고 쓰기가 없다 — 거절이 여기서 나야 이력이 안 더러워진다.
        plan = self._plan_revert(store_id=store_id, group_id=group_id)

        # 4 시간표와 이력을 한 경계 안에서 앉힌다.
        revert_group_id = uuid7()
        with self.unit_of_work:
            saved = self._apply_revert(plan, member_id=member_id, revert_group_id=revert_group_id, now=now)

        # 5 감사. 저장 성공 뒤다.
        logger.info(
            "시간표 변경 되돌리기",
            extra={
                "_obs": {
                    "event": "zone_schedule_change_reverted",
                    "log_group": "audit",
                    "payload": {
                        "member_id": session.member_id,
                        "store_id": session.store_id,
                        "zone_id": str(plan.zone_id),
                        "reverted_group_id": str(group_id),
                        "group_id": str(revert_group_id),
                        "entry_count": len(plan.changes),
                    },
                }
            },
        )
        return ScheduleRevertResult(
            reverted_group_id=group_id,
            group_id=revert_group_id,
            schedule=ZoneScheduleResult.of(plan.zone_id, saved),
        )

    def _plan_revert(self, *, store_id: UUID, group_id: UUID) -> _RevertPlan:
        """무를 묶음을 고르고 무르고 난 모양을 세운다. **아무것도 안 쓴다.**

        NOTE **마지막 묶음 판정과 저장 사이는 창이다.** 그 사이에 다른 걸음이 앉으면 이
        되돌리기가 그것을 덮는다. 창을 닫는 것은 이 층이 아니라 교체 슬롯이 잡는 존 락이고
        (`ZoneScheduleRepository.replace_all`), 그 락 안에서 줄을 서므로 두 되돌리기가
        동시에 같은 묶음을 무는 일은 없다.

        Raises:
            AppException: 위 `execute` 의 Raises 그대로.
        """
        changes = self.zone_schedule_change_repository.find_by_group(store_id=store_id, group_id=group_id)
        # 존 귀속이 풀린 묶음(존이 지워졌다)도 여기서 접는다 — 되돌릴 시간표 자체가 없다.
        zone_id = changes[0].zone_id if changes else None
        if zone_id is None:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND)

        # **마지막 묶음만 무른다.** 이미 되돌린 묶음이 여기 걸리는 것도 같은 판정이다 —
        # 그때는 `REVERT` 묶음이 그 위에 앉아 있다(모듈 docstring).
        latest = self.zone_schedule_change_repository.find_latest_group(zone_id=zone_id)
        if not latest or latest[0].group_id != group_id:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_REVERT_STALE)

        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)
        restored = zone_schedule_change_service.switches_before(zone_id, schedules, changes)
        return _RevertPlan(store_id=store_id, zone_id=zone_id, changes=changes, restored=restored)

    def _apply_revert(
        self,
        plan: _RevertPlan,
        *,
        member_id: UUID,
        revert_group_id: UUID,
        now: datetime,
    ) -> list[ZoneSchedule]:
        """되돌린 시간표를 앉히고, 무른 사실을 새 묶음으로 남긴다. **경계 안에서만 부른다.**

        새 이력의 `kind` 는 되돌리는 **동작**을 말하고(`undoing_kind`), `before_c`/`after_c`
        는 원행의 것을 그대로 맞바꾼다 — 지금 값이 원행의 `after_c` 이고 앉히는 값이 원행의
        `before_c` 이므로 그 맞바꿈이 곧 이 걸음의 사실이다.

        Returns:
            되돌린 뒤의 전환점 전량 — 저장소가 되돌려준 것이다.

        Raises:
            AppException: 판정과 여기 사이에 존이 사라졌으면
                ZONE_SCHEDULE_CHANGE_NOT_FOUND — 경계가 롤백하므로 남는 것도 없다.
        """
        saved = self.zone_schedule_repository.replace_all(
            store_id=plan.store_id, zone_id=plan.zone_id, schedules=plan.restored
        )
        if plan.restored and not saved:
            # 넣을 것이 있는데 아무것도 안 남았다 = 판정과 여기 사이에 존이 사라졌다.
            # 되돌린 결과가 빈 시간표인 경우(전부 `CREATED` 였다)와 겸하므로 그때만 그렇게 읽는다.
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND)

        self.zone_schedule_change_repository.record(
            changes=[
                ZoneScheduleChange(
                    id=uuid7(),
                    group_id=revert_group_id,
                    store_id=plan.store_id,
                    zone_id=plan.zone_id,
                    iso_weekday=change.iso_weekday,
                    at=change.at,
                    kind=zone_schedule_change_service.undoing_kind(change.kind),
                    before_c=change.after_c,
                    after_c=change.before_c,
                    cause=ScheduleChangeCause.REVERT,
                    actor_member_id=member_id,
                    created_at=now,
                )
                for change in plan.changes
            ]
        )
        return saved
