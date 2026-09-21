"""adapters/outbound · PostgresRepository — `ZoneModeQueries` 의 Postgres 구현."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_operation_mode import ZoneOperationModeRow
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.ports.contracts.zone import ZoneWithModeView
from app.core.ports.queries.zone_mode_queries import ZoneModeQueries


class PostgresZoneModeQueries(ZoneModeQueries):
    """정본 저장소(`PostgresZoneOperationModeRepository`)와 같은 `sessionmaker` 를 받는다.

    전부 읽기 메서드라 `write_tx()` 를 쓰지 않는다 — `session_factory()` 를 직접 열어
    커밋 없이 `with` 종료 시 `Session.close()` 의 암묵적 rollback 으로 닫힌다(정본 쪽
    "메서드 하나 = Session 하나" 경계 그대로).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Zone + operation mode                                                #
    # ------------------------------------------------------------------ #

    def find_modes_by_store(self, *, store_id: UUID, now: datetime) -> list[ZoneWithModeView]:
        # N+1 회피: 존 목록 1쿼리 + 현재 지시 1쿼리 + 다음 예약 1쿼리로 당겨 파이썬에서
        # 조립한다(`PostgresZoneQueries.find_zones_with_aircons` 와 같은 모양).
        zones = ZoneRow.__table__
        modes = ZoneOperationModeRow.__table__
        with self.session_factory() as session:
            zone_rows = (
                session.execute(
                    select(zones.c.id, zones.c.name)
                    .where(zones.c.store_id == store_id)
                    .order_by(zones.c.created_at)
                )
                .mappings()
                .all()
            )

            if not zone_rows:
                # 존이 없으면(매장이 없어도 마찬가지) 지시 조회를 발행하지 않는다.
                return []

            zone_ids = [row["id"] for row in zone_rows]

            # 지금 도는 모드 — 살아 있고 이미 효력이 시작된 것 중 **가장 늦은** 것.
            # 술어 셋이 정본 슬롯(`find_effective`)과 같은 것이라 두 경로의 답이 갈리지 않는다.
            current_rows = (
                session.execute(
                    select(modes.c.zone_id, modes.c.mode, modes.c.effective_at)
                    .where(
                        modes.c.zone_id.in_(zone_ids),
                        modes.c.cancelled_at.is_(None),
                        modes.c.effective_at <= now,
                    )
                    .order_by(modes.c.zone_id, modes.c.effective_at.desc())
                    .distinct(modes.c.zone_id)
                )
                .mappings()
                .all()
            )

            # 다음 전환 — 살아 있는 **미래** 지시 중 가장 **이른** 것. 화면의 "20:00 까지" 다.
            upcoming_rows = (
                session.execute(
                    select(modes.c.zone_id, modes.c.effective_at)
                    .where(
                        modes.c.zone_id.in_(zone_ids),
                        modes.c.cancelled_at.is_(None),
                        modes.c.effective_at > now,
                    )
                    .order_by(modes.c.zone_id, modes.c.effective_at)
                    .distinct(modes.c.zone_id)
                )
                .mappings()
                .all()
            )

        current = {row["zone_id"]: row for row in current_rows}
        until = {row["zone_id"]: row["effective_at"] for row in upcoming_rows}

        views: list[ZoneWithModeView] = []
        for row in zone_rows:
            # 지시가 없는 존은 `AUTO` 이고 시작점이 없다 — 없는 시각을 지어 넣지 않는다.
            effective = current.get(row["id"])
            views.append(
                ZoneWithModeView(
                    zone_id=row["id"],
                    zone_name=row["name"],
                    mode=effective["mode"] if effective is not None else OperationMode.AUTO,
                    effective_at=effective["effective_at"] if effective is not None else None,
                    until=until.get(row["id"]),
                )
            )
        return views
