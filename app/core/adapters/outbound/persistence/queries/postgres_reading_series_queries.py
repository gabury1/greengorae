"""adapters/outbound · PostgresRepository — `ReadingSeriesQueries` 의 Postgres 구현."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import INTERVAL
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.device import NodeRow
from app.core.adapters.outbound.persistence.orm.telemetry import SensorReadingRow
from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.support.row_converters import _float_or_none
from app.core.ports.contracts.telemetry import ZoneReadingBucketView
from app.core.ports.queries.reading_series_queries import ReadingSeriesQueries

# 온습도를 올리는 노드 종류. 같은 술어를 `list_store_aircon_snapshots` 가 이미 쓴다 —
# IR 노드는 명령을 쏘기만 하고 리딩을 안 올리므로, 빼면 그 노드가 평균에 0건으로 섞인다.
_SENSOR_NODE = "SENSOR_NODE"


class PostgresReadingSeriesQueries(ReadingSeriesQueries):
    """정본 저장소(`PostgresTelemetryRepository`)와 같은 `sessionmaker` 를 받는다.

    읽기 메서드뿐이라 `write_tx()` 를 쓰지 않는다 — `session_factory()` 를 직접 열어 커밋
    없이 `with` 종료 시 `Session.close()` 의 암묵적 rollback 으로 닫힌다(형제 조회 어댑터
    `PostgresZoneScheduleQueries` 와 같은 "메서드 하나 = Session 하나" 경계).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Zone reading series                                                  #
    # ------------------------------------------------------------------ #

    def find_zone_reading_buckets(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        start: datetime,
        end: datetime,
        bucket: timedelta,
    ) -> list[ZoneReadingBucketView]:
        readings = SensorReadingRow.__table__
        nodes = NodeRow.__table__
        zones = ZoneRow.__table__

        # 구역은 리딩이 저장 순간 적은 존이다 — 노드를 옮겨도 옛 리딩은 옛 구역에 남는다.
        # 노드는 센서 노드만 고르려고 걸고, 매장 경계는 `zones` 조인을 지나서만 걸린다.
        scoped = readings.join(nodes, nodes.c.id == readings.c.node_id).join(
            zones, zones.c.id == readings.c.zone_id
        )
        # 눈금. `INTERVAL` 로 타입을 못박는 것은 psycopg 가 `timedelta` 를 그냥 보내면
        # 드라이버 추론에 맡기게 되기 때문이다 — 셋 중 첫 인자가 `interval` 이라야
        # `date_bin` 이 잡힌다.
        bucket_at = func.date_bin(literal(bucket, INTERVAL), readings.c.measured_at, literal(start)).label(
            "bucket_at"
        )

        stmt = (
            select(
                bucket_at,
                func.avg(readings.c.temperature).label("temperature_c"),
                # 습도는 nullable 이라 `avg` 가 NULL 을 빼고 센다 — 전부 비면 결과도 NULL 이다.
                func.avg(readings.c.humidity).label("humidity_percent"),
            )
            .select_from(scoped)
            .where(
                zones.c.store_id == store_id,
                readings.c.zone_id == zone_id,
                nodes.c.node_type == _SENSOR_NODE,
                # 창은 **원본 컬럼**에 건다 — 눈금 쪽에 걸면 인덱스를 못 탄다(모듈 docstring).
                readings.c.measured_at >= start,
                readings.c.measured_at < end,
            )
            .group_by(bucket_at)
        )

        with self.session_factory() as session:
            rows = session.execute(stmt).mappings().all()

        measured = {
            row["bucket_at"]: (
                _float_or_none(row["temperature_c"]),
                _float_or_none(row["humidity_percent"]),
            )
            for row in rows
        }
        # 창 전체의 눈금을 깔고 위에서 읽은 것을 얹는다 — 잰 값이 없는 자리는 두 칸이
        # `None` 인 표본으로 남는다. 정렬은 이 셈이 정한다(SQL 의 `ORDER BY` 가 아니다).
        #
        # 눈금 수를 **먼저 세고** 그만큼 돈다. `while at < end` 로 쌓으면 폭이 0 이하로
        # 들어온 날 프로세스가 멈춘 채 안 돌아온다 — 나눗셈은 그 자리에서 터진다.
        span = end - start
        count = span // bucket + (1 if span % bucket else 0) if span > timedelta(0) else 0
        samples: list[ZoneReadingBucketView] = []
        for index in range(count):
            at = start + bucket * index
            temperature_c, humidity_percent = measured.get(at, (None, None))
            samples.append(
                ZoneReadingBucketView(at=at, temperature_c=temperature_c, humidity_percent=humidity_percent)
            )
        return samples
