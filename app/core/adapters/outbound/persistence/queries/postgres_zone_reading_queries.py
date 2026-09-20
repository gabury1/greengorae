"""adapters/outbound · PostgresRepository — `ZoneReadingQueries` 의 Postgres 구현(S4 C3).

`postgres_store_queries.list_store_aircon_snapshots` 의 LATERAL 선례(에어컨별 최신 리딩
한 건)를 빌리되 `aircons.zone_id IS NOT NULL` 로 좁힌다 — 규칙 판정은 배정 안 된 에어컨을
모른다. 정본(`PostgresStoreQueries`)과는 **파일 단위로 남남**이다 — import-linter 독립성
계약이 파일 단위라 서로 import 하지 않는다.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import Text, select, true
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.device import AirconRow, NodeRow
from app.core.adapters.outbound.persistence.orm.telemetry import SensorReadingRow
from app.core.adapters.outbound.persistence.support.row_converters import _float_or_none
from app.core.ports.contracts.store import StoreAirconSnapshotView
from app.core.ports.queries.zone_reading_queries import ZoneReadingQueries


class PostgresZoneReadingQueries(ZoneReadingQueries):
    """container 소유의 단일 `sessionmaker` 를 받는다(형제 조회 어댑터와 동형).

    메서드 하나 = `Session` 하나. 조회 전용이라 쓰기 트랜잭션(`write_tx()`)이 없다 —
    `session_factory()` 를 직접 열어 커밋 없이 `with` 종료 시 `Session.close()` 의
    암묵적 rollback 으로 닫힌다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def find_latest_readings_by_store(self, store_id: UUID) -> list[StoreAirconSnapshotView]:
        aircons = AirconRow.__table__
        sensor_readings = SensorReadingRow.__table__
        nodes = NodeRow.__table__

        # 에어컨별 최신 리딩 한 건 — LATERAL 선례(`postgres_store_queries.
        # list_store_aircon_snapshots`)를 그대로 빌린다. 중복 SENSOR_NODE(OFFLINE
        # 교체 등)가 있어도 `limit(1)` 이 최신 것만 남긴다.
        latest = (
            select(sensor_readings.c.temperature, sensor_readings.c.humidity, sensor_readings.c.measured_at)
            .select_from(sensor_readings.join(nodes, nodes.c.id == sensor_readings.c.node_id))
            .where(nodes.c.aircon_id == aircons.c.id, nodes.c.node_type == "SENSOR_NODE")
            .order_by(sensor_readings.c.measured_at.desc(), sensor_readings.c.id.desc())
            .limit(1)
            .lateral("latest")
        )

        stmt = (
            select(
                aircons.c.id.cast(Text).label("aircon_id"),
                aircons.c.name.label("aircon_name"),
                aircons.c.zone_id.cast(Text).label("zone_id"),
                latest.c.temperature.label("latest_temperature_c"),
                latest.c.humidity.label("latest_humidity_percent"),
                latest.c.measured_at.label("latest_sensor_seen_at"),
            )
            .select_from(aircons.outerjoin(latest, true()))
            .where(
                aircons.c.store_id == store_id,
                aircons.c.status == "ACTIVE",
                # 규칙 판정은 존 축으로 접는 계산이라 배정 안 된 에어컨은 낼 이유가
                # 없다(포트 docstring) — `list_store_aircon_snapshots` 와 갈리는 자리.
                aircons.c.zone_id.is_not(None),
            )
            .order_by(aircons.c.name.asc(), aircons.c.created_at.asc(), aircons.c.id.asc())
        )

        with self.session_factory() as session:
            rows = session.execute(stmt).mappings().all()

        return [
            StoreAirconSnapshotView(
                aircon_id=row["aircon_id"],
                aircon_name=row["aircon_name"],
                zone_id=row["zone_id"],
                latest_temperature_c=_float_or_none(row["latest_temperature_c"]),
                latest_humidity_percent=_float_or_none(row["latest_humidity_percent"]),
                latest_sensor_seen_at=row["latest_sensor_seen_at"],
            )
            for row in rows
        ]
