"""adapters/outbound · PostgresRepository — `ReadingSeriesQueries` 의 Postgres 구현.

리딩 표를 한 번 읽어 눈금별 평균을 내고, 그 위에 창 전체의 눈금을 깔아 빈 자리를 채운다.
원측정 한 줄씩 읽는 정본(`PostgresTelemetryRepository.find_sensor_readings`)과 **파일이
갈려 있다**: import-linter 독립성 계약이 파일 단위라 서로 import 하지 않는다
(`PostgresZoneQueries` ↔ `PostgresZoneRepository` 가 같은 자리·같은 근거).

## 눈금은 `date_bin` 이 만든다 — `time_bucket` 이 아니다

같은 일을 하는 TimescaleDB 함수가 `time_bucket` 이지만 **이 DB 에는 그 확장이 없다.**
`migrations/versions/20260606_0001_mvp_schema.py:281` 이 hypertable 을 걷은 것을 명시하고
(Supabase PG17 미지원), 실측으로도 없다. 재는 명령:
`psql -c "select count(*) from pg_extension where extname='timescaledb'"` → 0.
그래서 `sensor_readings` 는 **hypertable 이 아니고**(형제 어댑터
`postgres_telemetry_repository` 가 같은 사실을 같은 근거로 적어 뒀다), 눈금은 Postgres 14
부터 코어에 있는 `date_bin(stride, source, origin)` 으로 낸다 — 인자 셋이 `time_bucket` 과
같은 뜻이라 확장이 들어오는 날 함수 이름만 갈면 된다.

원점을 `start` 로 준다. 벽시계 정각 같은 고정 원점을 쓰면 창 왼쪽 끝에 반만 찬 눈금이
생겨 그 표본만 다른 폭의 평균이 된다(포트 docstring).

## 창을 `measured_at` 으로 좁히는 것이 인덱스 조건이다

`ix_sensor_readings_node_measured_at` 이 `(node_id, measured_at desc)` 이고 PK 도
`(measured_at, id)` 다. 술어를 눈금 쪽(`date_bin(...) between ...`)에 걸면 컬럼이 함수에
싸여 그 인덱스를 못 탄다 — 그래서 창은 **원본 컬럼 부등식**으로 건다.

## 빈 눈금은 Python 이 채운다

SQL 로 채우려면 `generate_series` 를 왼쪽에 두고 리딩을 `LEFT JOIN` 해야 하는데, 그러면
창 술어가 조인 조건으로 들어가면서 위의 인덱스 조건이 깨진다. 채우는 규칙은 창과
해상도만으로 정해져 저장 상태를 안 보므로, 문장을 인덱스에 맞춰 두고 눈금은 받은 인자로
세는 쪽을 골랐다. **부르는 쪽에 미루지 않는 것은 포트 계약이 "빈 눈금도 배열에 남는다"
이기 때문이다** — 계약을 창구로 넘기면 구현이 둘 이상 설 때 채우는 규칙이 갈린다.

**매장 경계는 `aircons.store_id` 로 건다.** 구역 술어(`aircons.zone_id`)와 같은 행에 있어
조인이 하나도 안 는다. 두 축이 갈리지 않는 것은 배정 창구가 먼저 막기 때문이다 —
`AssignAirconToZoneUsecase` 가 남의 매장 에어컨을 `ZONE_AIRCON_NOT_IN_STORE` 로 접는다.

**에어컨 상태로 거르지 않는다.** 형제 투영(`list_store_aircon_snapshots`)이 `ACTIVE` 만
세는 것은 그쪽이 **지금** 있는 장비를 목록으로 내기 때문이고, 여기는 그 구역이 **그때**
잰 값을 낸다 — 접힌 에어컨의 옛 리딩을 빼면 장비를 교체한 날 그래프가 통째로 끊긴다.

**엔티티를 안 세운다.** 이 슬롯이 내는 것은 눈금 평균이라 리딩 행을 복원할 일이 없고,
그래서 `support/*_row_converters` 에 공유 변환기를 두지 않았다(형제 조회 어댑터와 같은
자리).
"""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import INTERVAL
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.device import AirconRow, NodeRow
from app.core.adapters.outbound.persistence.orm.telemetry import SensorReadingRow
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
        aircons = AirconRow.__table__

        # 구역으로 가는 두 홉. 리딩 → 노드 → 에어컨이고, 구역은 에어컨의 칼럼이다.
        scoped = readings.join(nodes, nodes.c.id == readings.c.node_id).join(
            aircons, aircons.c.id == nodes.c.aircon_id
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
                aircons.c.store_id == store_id,
                aircons.c.zone_id == zone_id,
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
