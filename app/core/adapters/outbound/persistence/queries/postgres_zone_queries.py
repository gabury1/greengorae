"""adapters/outbound · PostgresRepository — `ZoneQueries` 의 Postgres 구현."""

from __future__ import annotations

from typing import Optional
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.device import AirconRow
from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.support.device_row_converters import to_aircon
from app.core.adapters.outbound.persistence.support.zone_row_converters import to_zone
from app.core.domain.models.device.aircon import Aircon
from app.core.ports.contracts.zone import ZoneWithAirconsView
from app.core.ports.queries.zone_queries import ZoneQueries


class PostgresZoneQueries(ZoneQueries):
    """정본 저장소(`PostgresZoneRepository`)와 같은 `sessionmaker` 를 받는다.

    전부 읽기 메서드라 `write_tx()` 를 쓰지 않는다 — `session_factory()` 를 직접 열어
    커밋 없이 `with` 종료 시 `Session.close()` 의 암묵적 rollback 으로 닫힌다(정본 쪽
    "메서드 하나 = Session 하나" 경계 그대로).

    엔티티 변환은 `support/` 의 접두사 없는 공유 모듈에 있다(`zone_row_converters` ·
    `device_row_converters`) — 정본 구현과 조회 구현은 파일 단위 독립성 계약 때문에
    서로를 import 할 수 없어서다.

    **오프라인 임계를 안 받는다.** 에어컨은 `last_seen_at` 기반 표시 판정 대상이 아니라
    복원 변환기(`to_aircon`)에 임계 인자가 없다 — `PostgresDeviceQueries` 가 임계 둘을
    받는 것은 허브·노드를 세우기 때문이고, 여기는 그 엔티티를 안 세운다. 안 쓰는 인자를
    받으면 조립기가 그걸 넘기다 TypeError 로 터진다(`PostgresStoreRepository` 선례).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Zone + aircons                                                       #
    # ------------------------------------------------------------------ #

    def find_zones_with_aircons(self, store_id: UUID) -> list[ZoneWithAirconsView]:
        # N+1 회피: 존 목록 1쿼리 + 그 매장의 배정 에어컨 전량 1쿼리로 당겨 파이썬에서
        # 조립한다(`PostgresDeviceQueries.find_aircons_with_nodes` 와 같은 모양).
        zones = ZoneRow.__table__
        aircons = AirconRow.__table__
        with self.session_factory() as session:
            zone_rows = (
                session.execute(
                    select(zones).where(zones.c.store_id == store_id).order_by(zones.c.created_at)
                )
                .mappings()
                .all()
            )

            if not zone_rows:
                return []

            zone_ids = [row["id"] for row in zone_rows]
            # 에어컨 쪽에도 매장 술어를 함께 건다. `zone_id.in_(...)` 만으로도 오늘은 같은
            # 행이 걸리지만(존이 매장을 넘지 않는다), 술어를 하나만 두면 그 사실이 여기
            # 계약이 되어 버린다 — 매장 경계는 조회하는 쪽이 직접 건다.
            aircon_rows = (
                session.execute(
                    select(aircons)
                    .where(aircons.c.store_id == store_id, aircons.c.zone_id.in_(zone_ids))
                    .order_by(aircons.c.created_at)
                )
                .mappings()
                .all()
            )

        by_zone: dict[UUID, list[Aircon]] = {}
        for row in aircon_rows:
            by_zone.setdefault(row["zone_id"], []).append(to_aircon(row))

        return [
            ZoneWithAirconsView(zone=to_zone(row), aircons=by_zone.get(row["id"], [])) for row in zone_rows
        ]

    def find_zones_with_aircons_for_stores(
        self, store_ids: list[UUID]
    ) -> dict[UUID, list[ZoneWithAirconsView]]:
        # 단건판과 같은 두 문장을 매장 조건만 `IN` 으로 바꿔 낸다. 차례도 같다 — 매장 안에서는
        # 생성순이고, 아래에서 매장으로 나눌 때 그 차례를 그대로 둔다.
        if not store_ids:
            return {}
        zones = ZoneRow.__table__
        aircons = AirconRow.__table__
        with self.session_factory() as session:
            zone_rows = (
                session.execute(
                    select(zones).where(zones.c.store_id.in_(store_ids)).order_by(zones.c.created_at)
                )
                .mappings()
                .all()
            )

            if not zone_rows:
                return {}

            zone_ids = [row["id"] for row in zone_rows]
            aircon_rows = (
                session.execute(
                    select(aircons)
                    .where(aircons.c.store_id.in_(store_ids), aircons.c.zone_id.in_(zone_ids))
                    .order_by(aircons.c.created_at)
                )
                .mappings()
                .all()
            )

        # 에어컨은 (매장, 존) 둘 다 맞아야 붙는다 — 단건판이 매장 술어를 에어컨에도 거는 것과 같다.
        by_zone: dict[tuple[UUID, UUID], list[Aircon]] = {}
        for row in aircon_rows:
            by_zone.setdefault((row["store_id"], row["zone_id"]), []).append(to_aircon(row))

        by_store: dict[UUID, list[ZoneWithAirconsView]] = {}
        for row in zone_rows:
            by_store.setdefault(row["store_id"], []).append(
                ZoneWithAirconsView(zone=to_zone(row), aircons=by_zone.get((row["store_id"], row["id"]), []))
            )
        return by_store

    def find_zone_with_aircons(self, store_id: UUID, zone_id: UUID) -> Optional[ZoneWithAirconsView]:
        zones = ZoneRow.__table__
        aircons = AirconRow.__table__
        with self.session_factory() as session:
            zone_row = (
                session.execute(select(zones).where(zones.c.id == zone_id, zones.c.store_id == store_id))
                .mappings()
                .one_or_none()
            )
            if zone_row is None:
                # 존이 없거나 타 매장 소유 — 아래 에어컨 조회를 발행하지 않는다.
                return None

            aircon_rows = (
                session.execute(
                    select(aircons)
                    .where(aircons.c.store_id == store_id, aircons.c.zone_id == zone_id)
                    .order_by(aircons.c.created_at)
                )
                .mappings()
                .all()
            )

        return ZoneWithAirconsView(
            zone=to_zone(zone_row),
            aircons=[to_aircon(row) for row in aircon_rows],
        )
