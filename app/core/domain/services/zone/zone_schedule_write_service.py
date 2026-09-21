"""domain · Service — 전환점 하나를 고치고, 그 변경을 이력으로 남기는 **한 단위**.

세 창구가 이 셋을 부른다 — 피드백 조정·확장이 `update`, 시간표 편집(대시보드의 운영자와
모바일의 점주가 같은 유즈케이스로 한다)이 셋 다. 어느 쪽이든 **시간표를 건드리는 것과
이력을 남기는 것이 갈리면 안 된다**: 갈리면 시간표는 바뀌었는데 그 값이 왜 그렇게 됐는지
답할 자리가 없는 상태가 남고, 확장은 *"그 조정 전 값"* 을 잃어 형제 구간을 못 찾는다.

**그래서 경계를 이 서비스가 연다.** 원자성을 *"경계 안에서만 부른다"* 는 문장으로 걸면
규칙의 소유자가 부르는 쪽 전부가 되고, 그중 하나가 빠뜨리는 날 아무것도 그것을 안 잡는다.
더 넓은 경계 안에서 불려도 값이 없어지지 않는다 — `UnitOfWork.__enter__` 가 **이미 열려
있으면 그 경계에 합류**하고 커밋은 가장 바깥이 한다(포트 docstring: *"부르는 쪽은 자기가
중첩인지 알 필요가 없다"*). 여러 변경이 한 묶음인 창구는 자기 경계를 열고 그 안에서 이
슬롯들을 차례로 부른다.

**무엇이 바뀌었나를 대조로 알아내지 않는다.** 이 층은 자기가 무엇을 했는지 이미 안다 —
`create` 는 세운 좌표를, `delete` 는 지운 좌표와 값을, `update` 는 잠근 값과 고친 값을 손에
쥔 채로 이력 행을 세운다. **셋 다 그 값을 존 락 안에서 얻는다** — `create` 와 `delete` 는
자기 문장의 `RETURNING` 으로, `update` 는 콜백으로. 밖에서 미리 읽어 넘긴 값을 이력에
실으면 그 사이에 남이 고쳤을 때 추적 화면이 존재한 적 없는 값을 싣는다. `create` 는 세울
좌표가 비어 있어 `RETURNING` 이 못 말하는 것 하나를 콜백에서 더 받는다 — **그 시각을
지배하던 설정 온도**(이력의 `before_c`)다.

**묶음(`group_id`)은 부르는 쪽이 짓는다.** 그 값이 저장 전에 이미 필요하기 때문이다 —
피드백 접수는 그것을 응답과 감사 로그에 싣고, 확장은 **원래 조정의 묶음을 그대로** 든다
(확장이 그 묶음에 얹혀야 추적 화면이 *"내가 누른 데"* 와 *"같이 번진 데"* 를 한 줄기로
그린다).

**실패를 채널 어휘로 말하지 않는다.** 부재는 값(`None`·`False`)으로, 좌표 충돌은
`ValueError` 로 낸다. 어느 404·409 로 옮길지는 창구가 정한다(창구마다 코드가 다르다) —
존 도메인의 규약이고 정본은 `domain/models/zone/zone.py` 모듈 docstring 이다.

주요 협력자
- `ZoneScheduleRepository`(포트): 전환점 정본. 행 단위 C/U/D 를 그대로 빌린다.
- `ZoneScheduleChangeRepository`(포트): 이력 정본. 변경 하나가 한 행이다.
- `UnitOfWork`(포트): 위 둘을 한 덩어리로 묶는 경계. 두 어댑터 다 `write_tx` 라 이 세션에
  합류한다(어댑터 클래스 docstring).
"""

from datetime import datetime, time
from typing import Callable
from uuid import UUID

from uuid6 import uuid7

from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import (
    Coordinate,
    ZoneScheduleChange,
    kind_of,
)
from app.core.ports.repositories.zone_schedule_change_repository import (
    ZoneScheduleChangeRepository,
)
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository
from app.core.ports.unit_of_work import UnitOfWork


class ZoneScheduleWriteService:
    """전환점 하나의 변경과 그 이력을 **한 트랜잭션**으로 진다."""

    def __init__(
        self,
        zone_schedule_repository: ZoneScheduleRepository,
        zone_schedule_change_repository: ZoneScheduleChangeRepository,
        unit_of_work: UnitOfWork,
    ):
        self.zone_schedule_repository = zone_schedule_repository
        self.zone_schedule_change_repository = zone_schedule_change_repository
        self.unit_of_work = unit_of_work

    # ------------------------------------------------------------------ #
    # 이력 한 행                                                           #
    # ------------------------------------------------------------------ #

    def _record(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        before: Coordinate | None,
        before_c: int | None,
        after: Coordinate | None,
        after_c: int | None,
        group_id: UUID,
        cause: ScheduleChangeCause,
        actor_member_id: UUID | None,
        now: datetime,
    ) -> None:
        """이 변경을 이력 한 행으로 남긴다. **셋이 공유하는 마지막 단계이다.**

        좌표는 **값 복사**다(FK 가 아니다) — 전환점이 지워져도 이력은 남아야 하고, 참조로
        걸면 그 삭제가 이력을 함께 데려가거나(CASCADE) 삭제 자체를 막는다(NO ACTION).

        `kind` 를 인자로 안 받는다. 좌표 두 벌이 그것을 정하고(`kind_of`), 부르는 쪽이 따로
        정하면 두 자리가 갈려 추적 목록이 거짓을 말한다.
        """
        self.zone_schedule_change_repository.record(
            changes=[
                ZoneScheduleChange(
                    id=uuid7(),
                    group_id=group_id,
                    store_id=store_id,
                    zone_id=zone_id,
                    before_iso_weekday=before[0] if before else None,
                    before_at=before[1] if before else None,
                    after_iso_weekday=after[0] if after else None,
                    after_at=after[1] if after else None,
                    kind=kind_of(before, after),
                    before_c=before_c,
                    after_c=after_c,
                    cause=cause,
                    actor_member_id=actor_member_id,
                    created_at=now,
                )
            ]
        )

    # ------------------------------------------------------------------ #
    # 전환점 하나 — 세우기 · 고치기 · 지우기                                #
    # ------------------------------------------------------------------ #

    def create(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        schedule: ZoneSchedule,
        mutate: Callable[[ZoneSchedule], tuple[ZoneSchedule, int | None]] | None = None,
        group_id: UUID,
        cause: ScheduleChangeCause,
        actor_member_id: UUID | None,
        now: datetime,
    ) -> ZoneSchedule | None:
        """없던 좌표에 전환점을 세우고 그 사실을 남긴다.

        **`mutate` 는 존 락 뒤에서 값을 정한다.** 세울 값이 *"락 안에서 읽은 지금 시간표"* 에
        달린 호출자를 위한 자리이고(포트 docstring), 안 넘기면 받은 엔티티가 그대로 저장된다.
        이력의 `after_c` 는 어느 쪽이든 저장소가 되읽어 준 값에서 온다.

        **콜백은 `(새 인스턴스, before_c)` 짝을 돌려준다**(S3). `ZoneSchedule` 이
        `frozen=True` 라(그 모듈 docstring) 받은 엔티티를 제자리에서 못 고친다 — 세울
        값을 담은 **새 인스턴스**와, 이력의 `before_c` 가 될 *"이 좌표가 생기기 전에 그
        시각을 지배하던 설정 온도"* 를 함께 반환한다. 몰라도 되면 `None` 이다. 세우기에는
        고치기의 `before` 가 없지만(빈 좌표였다) 그 시각에 유효하던 값은 있고, 그 값을
        아는 자리는 **락 안** 하나뿐이다 — 밖에서 읽어 넘기면 그 사이의 편집이 이력에서
        사라진다. 형제 슬롯 `update` 가 잠근 값을 콜백에서 낚아채는 것과 같은 근거다.

        Returns:
            저장된 전환점. 존이 없거나 남의 매장 것이면 `None` — 그때는 **이력도 안 남는다.**

        Raises:
            ValueError: 그 좌표에 전환점이 이미 있으면(저장소가 낸다).
        """
        governing: list[int | None] = [None]

        def mutate_then_capture(target: ZoneSchedule) -> ZoneSchedule:
            replacement, governing[0] = mutate(target)
            return replacement

        with self.unit_of_work:
            created = self.zone_schedule_repository.create(
                store_id=store_id,
                zone_id=zone_id,
                schedule=schedule,
                mutate=None if mutate is None else mutate_then_capture,
            )
            if created is None:
                return None
            self._record(
                store_id=store_id,
                zone_id=zone_id,
                before=None,
                before_c=governing[0],
                after=(created.iso_weekday, created.at),
                after_c=created.setpoint_c,
                group_id=group_id,
                cause=cause,
                actor_member_id=actor_member_id,
                now=now,
            )
        return created

    def update(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
        mutate: Callable[[ZoneSchedule], ZoneSchedule],
        group_id: UUID,
        cause: ScheduleChangeCause,
        actor_member_id: UUID | None,
        now: datetime,
    ) -> ZoneSchedule | None:
        """전환점 하나를 고치고 그 사실을 남긴다. 값도 좌표도 이 슬롯이 진다.

        **이전 값을 콜백 앞에서 낚아챈다.** 이력의 `before_*` 는 *"부르는 쪽이 아까 읽어 둔
        값"* 이 아니라 **저장소가 방금 잠근 값**이어야 한다 — 그 사이에 남이 고쳤으면 아까
        읽은 값은 이미 거짓이고, 그 거짓이 이력에 저장되면 추적 화면이 존재한 적 없는 값을
        *"이 값에서 바뀌었다"* 로 싣는다. 콜백은 잠근 행에서 복원한 엔티티를 받는 유일한
        자리라 여기서 베낀다.

        **콜백은 새 인스턴스를 돌려준다**(S3). `ZoneSchedule` 이 `frozen=True` 라(그 모듈
        docstring) 받은 엔티티를 제자리에서 못 고친다 — `capture_then_mutate` 가 콜백
        **앞**에서 옛 참조를 그대로 담아 두고(복사가 필요 없다: `frozen` 이라 그 인스턴스는
        이후로도 절대 안 바뀐다), 콜백이 돌려준 새 인스턴스를 그대로 저장소에 넘긴다.

        Returns:
            고쳐진 전환점. 그 좌표가 없거나 남의 매장 존이면 `None` — 이력도 안 남는다.

        Raises:
            ValueError: 콜백이 값 규칙을 어겼거나(새 인스턴스 구성이 낸다), 옮긴 좌표가
                차 있으면(저장소가 낸다). 둘 다 UPDATE 가 발행되기 전이라 남는 것이 없다.
        """
        captured: list[ZoneSchedule] = []

        def capture_then_mutate(schedule: ZoneSchedule) -> ZoneSchedule:
            captured.append(schedule)
            return mutate(schedule)

        with self.unit_of_work:
            updated = self.zone_schedule_repository.update(
                store_id=store_id,
                zone_id=zone_id,
                iso_weekday=iso_weekday,
                at=at,
                mutate=capture_then_mutate,
            )
            if updated is None:
                return None
            before = captured[0]
            self._record(
                store_id=store_id,
                zone_id=zone_id,
                before=(before.iso_weekday, before.at),
                before_c=before.setpoint_c,
                after=(updated.iso_weekday, updated.at),
                after_c=updated.setpoint_c,
                group_id=group_id,
                cause=cause,
                actor_member_id=actor_member_id,
                now=now,
            )
        return updated

    def delete(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
        group_id: UUID,
        cause: ScheduleChangeCause,
        actor_member_id: UUID | None,
        now: datetime,
    ) -> bool:
        """전환점 하나를 지우고 그 사실을 남긴다. 좌표도 지워진 값도 이 슬롯이 진다.

        **좌표만 받는다.** 전에는 엔티티를 받았다 — 지워진 값(`before_c`)을 부르는 쪽이
        미리 읽어 넘기는 모양이었는데, 그 읽기가 **존 락 앞**이었다: 락을 잡는 것은 이
        서비스가 아니라 저장소 쓰기 슬롯의 첫 단계라, 지우기가 요청의 첫 편집이면 미리 읽기와
        지우는 문장 사이에 남의 저장이 들어온다. 그러면 이력이 *"이 값이던 것을 지웠다"* 로
        존재한 적 없는 값을 싣는다. 지금은 지우는 문장이 되읽어 준 행에서 값을 가져오므로
        (`ZoneScheduleRepository.delete` 의 `RETURNING`) 그 창이 없다 — 형제 슬롯 `update`
        가 콜백으로 잠근 값을 낚아채는 것과 같은 근거다.

        Returns:
            지웠으면 `True`. 그 좌표가 없거나 남의 매장 존이면 `False` — 이력도 안 남는다.
        """
        with self.unit_of_work:
            removed = self.zone_schedule_repository.delete(
                store_id=store_id,
                zone_id=zone_id,
                iso_weekday=iso_weekday,
                at=at,
            )
            if removed is None:
                return False
            self._record(
                store_id=store_id,
                zone_id=zone_id,
                before=(removed.iso_weekday, removed.at),
                before_c=removed.setpoint_c,
                after=None,
                after_c=None,
                group_id=group_id,
                cause=cause,
                actor_member_id=actor_member_id,
                now=now,
            )
        return True
