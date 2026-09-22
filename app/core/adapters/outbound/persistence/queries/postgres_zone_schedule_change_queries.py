"""`ZoneScheduleChangeQueries` 의 Postgres 구현."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.member import MemberRow
from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_schedule_change import ZoneScheduleChangeRow
from app.core.ports.contracts.zone import ZoneScheduleChangeView
from app.core.ports.queries.zone_schedule_change_queries import ZoneScheduleChangeQueries


class PostgresZoneScheduleChangeQueries(ZoneScheduleChangeQueries):
    """정본 저장소(`PostgresZoneScheduleChangeRepository`)와 같은 `sessionmaker` 를 받는다.

    전부 읽기 메서드라 `write_tx()` 를 쓰지 않는다 — `session_factory()` 를 직접 열어
    커밋 없이 `with` 종료 시 `Session.close()` 의 암묵적 rollback 으로 닫힌다(정본 쪽
    "메서드 하나 = Session 하나" 경계 그대로).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # 추적 목록                                                            #
    # ------------------------------------------------------------------ #

    def list_changes(
        self,
        *,
        store_id: UUID,
        limit: int,
        after: tuple[datetime, UUID] | None,
    ) -> list[ZoneScheduleChangeView]:
        changes = ZoneScheduleChangeRow.__table__
        zones = ZoneRow.__table__
        members = MemberRow.__table__

        statement = select(
            changes.c.id,
            changes.c.group_id,
            changes.c.zone_id,
            zones.c.name.label("zone_name"),
            changes.c.before_iso_weekday,
            changes.c.before_at,
            changes.c.after_iso_weekday,
            changes.c.after_at,
            changes.c.kind,
            changes.c.before_c,
            changes.c.after_c,
            changes.c.cause,
            changes.c.actor_member_id,
            members.c.name.label("actor_name"),
            changes.c.created_at,
        ).select_from(
            # 둘 다 왼쪽 조인이다 — 안쪽으로 바꾸면 존이 지워진 이력과 시스템이 만든 이력이
            # 목록에서 사라진다(모듈 docstring).
            changes.outerjoin(zones, zones.c.id == changes.c.zone_id).outerjoin(
                members, members.c.id == changes.c.actor_member_id
            )
        )
        # 경계 술어는 이 표의 컬럼 하나다 — 조인으로 걸지 않는다. `zones` 를 지나 걸면 존이
        # 지워진 이력이 경계 밖으로 밀려나 목록에서 사라진다(`zone_id` 가 NULL 이라 조인이
        # 매장을 못 준다). 매장 귀속이 이 표에 직접 있는 이유가 그것이다.
        statement = statement.where(changes.c.store_id == store_id)

        if after is not None:
            after_created_at, after_id = after
            # NOTE **정렬 튜플과 keyset 튜플은 같아야 한다.** 아래 `order_by` 와 이 비교가
            # 같은 두 칸·같은 방향(DESC)이라 튜플 비교 한 줄로 닫힌다 — 하나라도 ASC 로
            # 바꾸면 동점 구간에서 판정이 뒤집혀 행이 겹치거나 빠진다.
            statement = statement.where(
                tuple_(changes.c.created_at, changes.c.id) < tuple_(after_created_at, after_id)
            )

        statement = statement.order_by(changes.c.created_at.desc(), changes.c.id.desc()).limit(limit)

        with self.session_factory() as session:
            rows = session.execute(statement).mappings().all()

        return [
            ZoneScheduleChangeView(
                id=row["id"],
                group_id=row["group_id"],
                zone_id=row["zone_id"],
                # 존이 지워졌으면 조인이 아무것도 안 준다 — 이름 없는 줄이 정상이다.
                zone_name=row["zone_name"],
                before_iso_weekday=row["before_iso_weekday"],
                before_at=row["before_at"],
                after_iso_weekday=row["after_iso_weekday"],
                after_at=row["after_at"],
                kind=row["kind"],
                before_c=row["before_c"],
                after_c=row["after_c"],
                cause=row["cause"],
                actor_member_id=row["actor_member_id"],
                actor_name=row["actor_name"],
                created_at=row["created_at"],
            )
            for row in rows
        ]
