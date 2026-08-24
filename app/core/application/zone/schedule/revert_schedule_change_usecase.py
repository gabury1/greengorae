"""application · Usecase — 마지막 시간표 변경 묶음을 **묶음째** 원래 값으로 되돌린다.

되돌리기 1탭이다. 오조작을 막는 세트의 본체가 이것이고(하드리밋·쿨다운은 보조),
피드백 일일 상한을 빼기로 한 근거도 *"되돌리기가 살아 있으면 상한은 사장님을 막기만
한다"* 였다(D8). 그래서 이 창구가 안 도는 것은 그 결정을 무르는 일이다.

- **묶음째다.** 확장을 쓰면 전환점 여럿이 한 `group_id` 로 함께 밀리는데(스펙 §3.2 —
  *"확장까지 한 건이면 묶음째"*), 그중 한 줄만 무르면 나머지가 밀린 채 남아 사장님이
  화면에서 본 *"한 번의 조작"* 과 되돌아간 범위가 어긋난다.
- **이력 행 하나가 곧 역연산 하나다** — 좌표를 맞바꾸면 그대로 나온다: 세운 것은 지우고,
  지운 것은 되세우고, 값이나 자리를 옮긴 것은 되돌린다. 어느 동작인지는 `kind` 가 아니라
  **좌표 두 벌**이 정하고(`kind_of`), 새 `REVERT` 행의 어휘도 거기서 나온다.
- **원행을 지우지 않는다.** 무른 사실을 `REVERT` 묶음으로 **새로 쌓는다** — 지우면
  *"이건 이미 되돌렸다"* 는 상태를 가질 데가 없어져 같은 묶음이 두 번 물린다(어휘
  `ScheduleChangeCause.REVERT` 가 같은 문장을 적어 뒀다).
- **마지막 묶음만 무른다.** 그보다 앞선 묶음을 무는 것은 그 뒤의 변경을 조용히 덮는
  일이라 409 로 접는다. 이미 되돌린 묶음이 여기 걸리는 것은 부수 효과가 아니라 같은
  판정이다 — 되돌리기가 남긴 `REVERT` 묶음이 그 위에 앉아 있기 때문이다.
- **판정도 쓰기도 경계 안이다.** 존 락을 먼저 잡고, 그 락 뒤에서 최신 묶음을 다시 잰 다음,
  역연산들과 `REVERT` 이력을 같은 트랜잭션에 앉힌다. 이 순서의 근거는 아래 「왜 판정이 락
  뒤여야 하나」다.

## 왜 판정이 락 뒤여야 하나

판정 재료(`find_by_group` · `find_latest_group`)를 `with` **앞에서** 읽으면, 쓰기 슬롯이
잡는 존 락이 창을 닫아 줄 것 같지만 **그 락은 쓰기만 줄 세우고 이미 읽어 둔 값의 낡음은 못
막는다.** 되돌리기는 *"이것이 아직 마지막 묶음인가"* 라는 판정 위에서 역연산을 거는 창구라,
그 판정이 낡으면 사이에 앉은 저장을 못 본 채 무른다.

락이 창을 오히려 **벌린다**는 것이 요점이다. 무경합일 때 판정과 쓰기 사이는 밀리초 단위지만,
같은 존을 저장하는 트랜잭션이 락을 쥐고 있으면 되돌리기는 교체 슬롯에서 **막혀 기다렸다가**
깨어나 낡은 값을 되쓴다 — 그 대기에는 상한이 없다.

    G  월 07:00  23 → 26   (되돌리려는 묶음)
    H  화 07:00  23 → 30   (그 사이에 커밋된 운영자 저장)

    낡은 판정으로 되쓰면 → 화 07:00 이 23 으로 되돌아간다. H 의 30 이 사라지고,
    그 위에 `REVERT` 가 앉아 H 를 되돌리는 길까지 막힌다(409). 화면에는 아무 사고도 안 보인다.

그래서 순서를 뒤집었다. **존 락 → 최신 묶음 재확인 → 시간표 재읽기 → 교체·기록** 이고,
재확인이 락 뒤라야 뜻을 갖는다(락 앞에서 재면 재확인과 락 사이가 다시 창이다). 그 순서가
성립하려면 판정에 쓰는 읽기 슬롯들이 경계에 **합류**해야 한다 — 그 예외의 근거는 각 포트와
어댑터 docstring 이 진다.

**이력의 `before_c` 도 그 순서 덕에 산다.** 새 `REVERT` 행의 `before_c` 는 *"되돌리기
직전 그 좌표의 값"* 을 주장하는데, 그 주장이 참인 근거는 락 뒤 재확인이 *"아직 G 가 마지막
묶음"* 을 보장한다는 것 하나다. 형제 창구(`SaveZoneScheduleUsecase`)는 그 재확인이 없어
이력의 `before_c` 가 낡을 수 있다고 자기 클래스 NOTE 에 자백해 뒀다 — 이 창구에는 그 병이
없다.

**같은 창을 지고 있는 형제가 셋이다** — `SaveZoneScheduleUsecase` · `CreateFeedbackUsecase`
(넛지) · `ExpandFeedbackUsecase`. 셋 다 판정 재료를 경계 밖에서 읽지만 성질이 다르다: 그쪽이
되쓰는 값은 클라이언트가 통째로 들고 온 payload 이거나 이력에서 되짚은 것이라, 락이 줄을
세우면 값 자체는 안 잃는다(잃는 것은 이력의 `before_c` 다). 되돌리기만 먼저 고친 것은 그
차이 때문이다.
"""

import logging
from datetime import datetime, time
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
from app.core.domain.services.zone.zone_schedule_write_service import (
    ZoneScheduleWriteService,
)
from app.core.ports.repositories.zone_repository import ZoneRepository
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

    가드를 전부 통과한 뒤에야 세워진다(`_AdjustPlan`·`_ExpandPlan` 과 같은 모양).
    """

    model_config = ConfigDict(frozen=True)

    store_id: UUID  # 매장 경계. 교체 슬롯이 이 값으로 `zones` 조인 술어를 건다
    zone_id: UUID  # 무를 존. 묶음의 행들이 전부 이 존 것임을 판정이 이미 봤다
    changes: list[ZoneScheduleChange]  # 무를 이력 묶음 전부 — 행마다 역연산 하나가 걸린다


class RevertScheduleChangeUsecase:
    """마지막 시간표 변경 묶음을 묶음째 되돌리고, 무른 사실을 새 이력으로 쌓는다."""

    def __init__(
        self,
        zone_repository: ZoneRepository,
        zone_schedule_repository: ZoneScheduleRepository,
        zone_schedule_change_repository: ZoneScheduleChangeRepository,
        zone_schedule_write_service: ZoneScheduleWriteService,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 존 정본을 받는 이유는 실재 확인이 아니라 **자물쇠**다 — 판정과 쓰기를 한
        # 트랜잭션에 묶으려면 그 트랜잭션 안에서 존 행을 잠글 슬롯이 필요하다
        # (`ZoneRepository.find(for_update=True)`). 실재 확인은 이력 묶음이 이미 한다.
        self.zone_repository = zone_repository
        self.zone_schedule_repository = zone_schedule_repository
        self.zone_schedule_change_repository = zone_schedule_change_repository
        self.zone_schedule_write_service = zone_schedule_write_service
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(
        self,
        *,
        session: MobileSession,
        group_id: UUID,
    ) -> ScheduleRevertResult:
        """그 묶음이 바꾼 것을 전부 원래 값으로 되돌린다.

        **판정부터 저장까지가 한 트랜잭션이다.** 순서가 이 창구의 본체다(모듈 docstring
        의 「왜 판정이 락 뒤여야 하나」).

        1. 묶음을 읽는다 — 없거나 남의 매장 것이면 404. 존 귀속이 풀린 묶음도 여기서
           접는다(되돌릴 시간표가 없다).
        2. **존 행을 잠근다.** 이 뒤로는 같은 존을 고치는 트랜잭션이 줄을 선다.
        3. 락 뒤에서 **그 존의 마지막 묶음인지** 다시 본다. 아니면 409 — 이미 되돌렸거나
           그 뒤로 또 바뀐 것이고, 둘 다 무르면 사이의 변경을 덮는다.
        4. 묶음의 이력 행마다 역연산을 건다 — **역순**이다. 좌표를 서로 넘겨준 편집이
           정순으로는 자기 자리에 부딪히기 때문이다.
        5. 걸음마다 시간표와 `REVERT` 이력이 함께 앉고, 걸음들끼리도 같은 트랜잭션이다.
           **원행은 안 지운다.**
        6. 무엇을 물렀는지 audit 로그로 남긴다 — 저장 뒤여야 "되돌렸다" 가 거짓이 안 된다.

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

        # 1~5 전부 한 경계 안이다. 거절(404·409)은 아무것도 안 쓴 채로 나가므로 이력이
        # 더러워지지 않는다 — 그 성질은 판정을 경계 밖에 두던 때와 같고, 달라진 것은
        # 판정이 존 락 **뒤**라는 것 하나다.
        revert_group_id = uuid7()
        with self.unit_of_work:
            plan = self._plan_revert(store_id=store_id, group_id=group_id)
            saved = self._apply_revert(plan, member_id=member_id, revert_group_id=revert_group_id, now=now)

        # 6 감사. 저장 성공 뒤다.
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
        """무를 묶음을 고른다. **경계 안에서만 부른다.**

        아무것도 안 쓰지만 **읽기가 전부 경계 안이어야 한다** — 그 이유가 이 메서드의
        본체다. 판정 재료를 경계 밖에서 읽으면 쓰기 슬롯이 잡는 존 락은 쓰기만 줄 세우고,
        줄 뒤에서 깨어난 이 창구가 *"이것이 마지막 묶음이다"* 라는 낡은 판정 위에서 역연산을
        건다(모듈 docstring 의 「왜 판정이 락 뒤여야 하나」).

        락 순서는 `zones → zone_schedules` 규약 그대로다(정본은
        `postgres_zone_repository` 모듈 docstring). 여기서 존을 먼저 잡고, 그 뒤 교체
        슬롯이 같은 존을 다시 잡은 다음 시간표를 만진다 — 같은 트랜잭션 안의 재취득이라
        새 자원이 아니고, 사슬에 잎이 붙는 순서도 안 바뀐다.

        Raises:
            AppException: 위 `execute` 의 Raises 그대로.
        """
        changes = self.zone_schedule_change_repository.find_by_group(store_id=store_id, group_id=group_id)
        # 존 귀속이 풀린 묶음(존이 지워졌다)도 여기서 접는다 — 되돌릴 시간표 자체가 없다.
        zone_id = changes[0].zone_id if changes else None
        if zone_id is None:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND)

        # ① **존 락.** 판정 재료를 읽기 전에 잡는다 — 뒤에 잡으면 읽은 값과 락 사이가
        #    다시 창이다. 존이 없거나 남의 매장 것이면 잠글 행이 없고, 그때는 되돌릴
        #    시간표도 없으므로 위와 같은 404 다.
        if self.zone_repository.find(store_id=store_id, zone_id=zone_id, for_update=True) is None:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND)

        # ② **마지막 묶음만 무른다** — 락 뒤에서 잰다. 이미 되돌린 묶음이 여기 걸리는 것도
        #    같은 판정이다: 그때는 `REVERT` 묶음이 그 위에 앉아 있다(모듈 docstring).
        latest = self.zone_schedule_change_repository.find_latest_group(zone_id=zone_id)
        if not latest or latest[0].group_id != group_id:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_REVERT_STALE)

        # ③ 되쓸 모양을 여기서 세우지 않는다. ②가 통과했다는 것은 *"지금 시간표는 그
        #    묶음이 앉은 직후의 모양"* 이라는 뜻이고, 그러면 **이력 행 하나가 곧 역연산
        #    하나**다 — 이전 모양을 통째로 재구성할 이유가 없다.
        return _RevertPlan(store_id=store_id, zone_id=zone_id, changes=changes)

    def _apply_revert(
        self,
        plan: _RevertPlan,
        *,
        member_id: UUID,
        revert_group_id: UUID,
        now: datetime,
    ) -> list[ZoneSchedule]:
        """이력 행마다 역연산을 걸고, 무른 뒤의 시간표를 낸다. **경계 안에서만 부른다.**

        **이력 행 하나가 곧 역연산 하나다.** 좌표를 맞바꾸면 그대로 나온다 — 세운 것은
        지우고, 지운 것은 되세우고, 값이나 자리를 옮긴 것은 되돌린다(`kind_of` 가 그
        대칭을 지고, 새 `REVERT` 행의 어휘도 거기서 나온다).

        | 원래 이력 | 무르기 |
        |---|---|
        | `CREATED` (전 좌표 없음) | 그 좌표를 **지운다** |
        | `DELETED` (후 좌표 없음) | `before_c` 로 그 좌표를 **되세운다** |
        | `UPDATED` · `MOVED` | 좌표와 값을 **`before_*` 로 되돌린다** |

        **역순으로 건다.** 한 묶음이 좌표를 서로 넘겨줬을 수 있어서다 — 예를 들어 `07:00`
        을 `06:50` 으로 옮기고 그 자리에 새 전환점을 세운 편집은, 정순으로 무르면 아직
        `07:00` 이 차 있는 채로 되돌리려다 충돌한다. 되돌리기는 저장의 거울이므로 순서도
        거울이다.

        **새 이력을 여기서 세우지 않는다.** 쓰기 서비스가 자기가 실제로 한 일로 남긴다 —
        `before_*` 가 *"부르는 쪽이 아까 읽어 둔 값"* 이 아니라 **저장소가 방금 잠근 값**
        이라야 하고, 그 자리를 아는 것은 그쪽뿐이다.

        Returns:
            무른 뒤 그 존의 전환점 전량 — 화면이 나머지를 자기 기억으로 그리지 않게
            응답이 전부를 싣는다(`ScheduleRevertResult`).

        Raises:
            AppException: 되돌릴 자리가 사라졌으면 ZONE_SCHEDULE_CHANGE_NOT_FOUND,
                되세울 좌표가 이미 차 있으면 ZONE_SCHEDULE_DUPLICATE — 경계가 롤백하므로
                남는 것도 없다.
        """
        for change in reversed(plan.changes):
            self._undo(change, plan=plan, member_id=member_id, group_id=revert_group_id, now=now)
        return self.zone_schedule_repository.find_all(store_id=plan.store_id, zone_id=plan.zone_id)

    def _undo(
        self,
        change: ZoneScheduleChange,
        *,
        plan: _RevertPlan,
        member_id: UUID,
        group_id: UUID,
        now: datetime,
    ) -> None:
        """이력 한 행의 역연산. 좌표 두 벌이 어느 동작인지 정한다(위 표).

        **`kind` 를 안 읽는다.** 좌표가 그 어휘의 정본이고(`kind_of`), 여기서 어휘를 다시
        분기하면 둘이 갈리는 날 되돌리기가 이력이 말하지 않는 일을 한다.
        """
        before, after = change.before_coordinate, change.after_coordinate
        common = {
            "store_id": plan.store_id,
            "zone_id": plan.zone_id,
            "group_id": group_id,
            "cause": ScheduleChangeCause.REVERT,
            "actor_member_id": member_id,
            "now": now,
        }
        try:
            if before is None and after is not None:
                # 세운 것을 지운다.
                done = self.zone_schedule_write_service.delete(
                    schedule=ZoneSchedule(
                        zone_id=plan.zone_id,
                        iso_weekday=after[0],
                        at=after[1],
                        setpoint_c=change.after_c,
                    ),
                    **common,
                )
            elif after is None and before is not None:
                # 지운 것을 되세운다.
                restored = self.zone_schedule_write_service.create(
                    schedule=ZoneSchedule(
                        zone_id=plan.zone_id,
                        iso_weekday=before[0],
                        at=before[1],
                        setpoint_c=change.before_c,
                    ),
                    **common,
                )
                done = restored is not None
            elif before is not None and after is not None:
                # 좌표와 값을 되돌린다. 값만 바뀐 행이면 좌표 대입이 같은 값을 다시 넣는다.
                def restore(
                    schedule: ZoneSchedule,
                    coordinate: tuple[int, time] = before,
                    setpoint_c: int | None = change.before_c,
                ) -> None:
                    schedule.iso_weekday = coordinate[0]
                    schedule.at = coordinate[1]
                    schedule.setpoint_c = setpoint_c

                reverted = self.zone_schedule_write_service.update(
                    iso_weekday=after[0], at=after[1], mutate=restore, **common
                )
                done = reverted is not None
            else:
                # 좌표가 전·후 모두 비었다 — 엔티티 검증이 막으므로 앉을 수 없는 행이다.
                raise AppException(ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND)
        except ValueError as error:
            # 되세울 좌표가 이미 차 있다 — 이 묶음 뒤에 앉은 저장이 그 자리를 썼다는 뜻인데,
            # `_plan_revert` ②가 마지막 묶음만 통과시키므로 오늘 이 가지는 안 열린다.
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE, detail=str(error)) from error
        if not done:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_CHANGE_NOT_FOUND)
