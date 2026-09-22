"""adapters/outbound · PostgresRepository — `ZoneScheduleQueries` 의 Postgres 구현."""

from __future__ import annotations

from datetime import time
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_schedule import ZoneScheduleRow
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.ports.contracts.zone import ZoneScheduleRunView
from app.core.ports.queries.zone_schedule_queries import ZoneScheduleQueries


class PostgresZoneScheduleQueries(ZoneScheduleQueries):
    """정본 저장소(`PostgresZoneScheduleRepository`)와 같은 `sessionmaker` 를 받는다.

    읽기 메서드뿐이라 `write_tx()` 를 쓰지 않는다 — `session_factory()` 를 직접 열어 커밋
    없이 `with` 종료 시 `Session.close()` 의 암묵적 rollback 으로 닫힌다(형제 조회 어댑터
    `PostgresZoneModeQueries` 와 같은 "메서드 하나 = Session 하나" 경계).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Zone + current run                                                   #
    # ------------------------------------------------------------------ #

    def find_runs_by_store(self, *, store_id: UUID, iso_weekday: int, at: time) -> list[ZoneScheduleRunView]:
        schedules = ZoneScheduleRow.__table__
        zones = ZoneRow.__table__
        # 매장 경계는 `zones` 조인을 지나서만 걸린다 — 이 표에 `store_id` 가 없다(D3).
        scoped = schedules.join(zones, zones.c.id == schedules.c.zone_id)

        with self.session_factory() as session:
            # 지금 도는 구간 — 그 요일에서 `at` 보다 앞선(**같은 시각 포함**) 마지막 것.
            # `kind` 를 함께 집는다(S2) — `setpoint_c` 의 널 여부로 화면이 종류를 역추론하지
            # 않게 저장값 그대로 낸다. `RULE` 은 `setpoint_c` 만으로 못 가르므로(S3) 아래에서
            # `rule` 도 같은 재료(`current_rows`)에서 함께 집는다.
            current_rows = (
                session.execute(
                    select(
                        schedules.c.zone_id,
                        schedules.c.setpoint_c,
                        schedules.c.kind,
                        schedules.c.rule,
                    )
                    .select_from(scoped)
                    .where(
                        zones.c.store_id == store_id,
                        schedules.c.iso_weekday == iso_weekday,
                        schedules.c.at <= at,
                    )
                    .order_by(schedules.c.zone_id, schedules.c.at.desc())
                    .distinct(schedules.c.zone_id)
                )
                .mappings()
                .all()
            )

            # 다음 전환 — `at` **뒤**(같은 시각 배제)의 첫 것. 화면의 *"오후 10시에 꺼져요"* 다.
            # 종류·설정 온도도 같은 행에서 집는다 — *"24℃로 바뀌어요"* 까지 한 문장으로 낸다.
            upcoming_rows = (
                session.execute(
                    select(schedules.c.zone_id, schedules.c.at, schedules.c.kind, schedules.c.setpoint_c)
                    .select_from(scoped)
                    .where(
                        zones.c.store_id == store_id,
                        schedules.c.iso_weekday == iso_weekday,
                        schedules.c.at > at,
                    )
                    .order_by(schedules.c.zone_id, schedules.c.at)
                    .distinct(schedules.c.zone_id)
                )
                .mappings()
                .all()
            )

        # 지금 칸(`kind`·`setpoint_c`)에는 지금 행의 값을, 다음 칸(`next_*`)에는 다음 행의 값을
        # 쓴다 — 서로 바꿔 집으면 화면이 다음 구간의 온도를 지금으로 그린다.
        current = {row["zone_id"]: row["setpoint_c"] for row in current_rows}
        # 지금 구간의 종류(S2). 존마다 "그 요일에서 앞선 마지막 전환점" 이 하나뿐이라
        # `setpoint_c` 와 같은 재료(`current_rows`)에서 함께 집는다.
        current_kind = {row["zone_id"]: ScheduleKind(row["kind"]) for row in current_rows}
        # 지금 구간의 규칙(S4). `JSONB(none_as_null=True)` 라 파이썬에 dict 또는 `None` 으로
        # 온다 — `ZoneScheduleRunView` 생성자가 dict 를 `ZoneScheduleRule` 로 그대로
        # 코어싱한다(`row["rule"]` 을 직접 읽는 정본 복원과 같은 자리).
        current_rule = {row["zone_id"]: row["rule"] for row in current_rows}
        upcoming = {row["zone_id"]: row for row in upcoming_rows}
        # 한쪽에만 뜬 존도 답이 있는 존이다 — 아침에 켜는 매장은 개점 전 지금 구간이 없고,
        # 마지막 전환점 뒤에는 다음이 없다. 합집합이라야 둘 다 살아 나온다.
        views = []
        for zone_id in dict.fromkeys([*current, *upcoming]):
            following = upcoming.get(zone_id)
            views.append(
                ZoneScheduleRunView(
                    zone_id=zone_id,
                    # 지금 구간이 없는 존(`current` 에 없음)도 `OFF` 다 — 그 요일의 앞선
                    # 전환점이 아예 없다는 뜻이고, 그것이 끄기 전환점과 같은 문장이다
                    # (`ZoneScheduleRunView.kind` docstring).
                    kind=current_kind.get(zone_id, ScheduleKind.OFF),
                    setpoint_c=current.get(zone_id),
                    next_switch_at=following["at"] if following is not None else None,
                    next_schedule_kind=ScheduleKind(following["kind"]) if following is not None else None,
                    next_setpoint_c=following["setpoint_c"] if following is not None else None,
                    rule=current_rule.get(zone_id),
                )
            )
        return views
