"""센서 보관 통합 — 실제 TimescaleDB 와 S3 호환 저장소(SeaweedFS)로 잰다.

CI 의 DB 는 보통 TimescaleDB 가 없는 `postgres:17-alpine` 이라, 아래 환경 변수가 없으면 건너뛴다.

    TEMPIO_TEST_TIMESCALE_URL         TimescaleDB 서버 주소. 이 서버에 시험 DB 를 새로 만들고 끝에 지운다
    TEMPIO_TEST_S3_ENDPOINT_URL       S3 호환 주소. 시험 버킷을 새로 만들고 끝에 비워 지운다
    TEMPIO_TEST_S3_ACCESS_KEY / TEMPIO_TEST_S3_SECRET_KEY   그 저장소의 자격 증명

시험은 자기 DB · 자기 버킷만 만들고 지운다. 이미 있는 DB 의 표는 건드리지 않는다.
"""

import csv
import gzip
import io
import os
import uuid
from datetime import UTC, datetime, timedelta
from functools import partial

import psycopg
import pytest
from psycopg import sql

from app.core.adapters.outbound.archive.postgres_sensor_chunk_store import PostgresSensorChunkStore
from app.core.adapters.outbound.archive.s3_object_archive import S3ObjectArchive, make_s3_client
from app.core.application.ops.archive_sensor_readings_usecase import ArchiveSensorReadingsUsecase
from app.core.ports.contracts.sensor_chunk import SensorChunk

TIMESCALE_URL = os.environ.get("TEMPIO_TEST_TIMESCALE_URL", "")
S3_ENDPOINT_URL = os.environ.get("TEMPIO_TEST_S3_ENDPOINT_URL", "")

pytestmark = pytest.mark.skipif(
    not (TIMESCALE_URL and S3_ENDPOINT_URL),
    reason="TEMPIO_TEST_TIMESCALE_URL 과 TEMPIO_TEST_S3_ENDPOINT_URL 이 있어야 돈다",
)

NOW = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
TABLE = "archive_it_readings"
# (날짜, 그 날의 행 수). 이웃한 날 셋과 떨어진 날 하나다.
DAYS = (
    (datetime(2026, 10, 20, tzinfo=UTC), 3),
    (datetime(2026, 10, 21, tzinfo=UTC), 2),
    (datetime(2026, 10, 22, tzinfo=UTC), 4),
    (datetime(2026, 11, 25, tzinfo=UTC), 1),
)


def dsn(url: str, dbname: str | None = None) -> str:
    base = url.replace("+psycopg", "", 1)
    return base if dbname is None else base.rsplit("/", 1)[0] + "/" + dbname


@pytest.fixture()
def database():
    """시험 DB 하나를 만들어 hypertable 을 세우고, 끝나면 DB 째로 지운다. 돌려주는 것은 연결 함수다."""
    name = f"archive_it_{uuid.uuid4().hex[:10]}"
    with psycopg.connect(dsn(TIMESCALE_URL), autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    connect = partial(psycopg.connect, dsn(TIMESCALE_URL, name))
    try:
        with connect() as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
            conn.execute(
                f"CREATE TABLE {TABLE} (id uuid NOT NULL, node_id uuid NOT NULL, temperature numeric(5,2) NOT NULL, "
                "humidity numeric(5,2), extra jsonb, measured_at timestamptz NOT NULL, "
                "created_at timestamptz NOT NULL DEFAULT now(), zone_id uuid, "
                f"CONSTRAINT pk_{TABLE} PRIMARY KEY (measured_at, id))"
            )
            conn.execute(f"SELECT create_hypertable('{TABLE}', by_range('measured_at', INTERVAL '1 day'))")
            conn.execute(
                f"ALTER TABLE {TABLE} SET (timescaledb.compress, timescaledb.compress_segmentby = 'node_id', "
                "timescaledb.compress_orderby = 'measured_at DESC, id DESC')"
            )
            node = uuid.UUID(int=1)
            for start, count in DAYS:
                for index in range(count):
                    # id 를 시각과 거꾸로 주어 정렬이 id 가 아니라 (measured_at, id) 임을 드러낸다.
                    conn.execute(
                        f"INSERT INTO {TABLE} (id, node_id, temperature, extra, measured_at) "
                        "VALUES (%s, %s, %s, %s::jsonb, %s)",
                        (
                            uuid.UUID(int=1000 - index - 10 * start.day),
                            node,
                            20 + index,
                            '{"k": "a,b\\nc"}' if index == 0 else None,
                            start + timedelta(hours=index + 1),
                        ),
                    )
        yield connect
    finally:
        with psycopg.connect(dsn(TIMESCALE_URL), autocommit=True) as admin:
            admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture()
def bucket(monkeypatch):
    """시험 버킷 하나를 만들고, 끝나면 비워 지운다. 돌려주는 것은 (클라이언트, 버킷 이름)이다."""
    access = os.environ.get("TEMPIO_TEST_S3_ACCESS_KEY")
    secret = os.environ.get("TEMPIO_TEST_S3_SECRET_KEY")
    if access and secret:
        monkeypatch.setenv("AWS_ACCESS_KEY_ID", access)
        monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", secret)
    client = make_s3_client(endpoint_url=S3_ENDPOINT_URL, region="us-east-1")
    name = f"archive-it-{uuid.uuid4().hex[:10]}"
    client.create_bucket(Bucket=name)
    try:
        yield client, name
    finally:
        listing = client.list_objects_v2(Bucket=name)
        for item in listing.get("Contents", []):
            client.delete_object(Bucket=name, Key=item["Key"])
        client.delete_bucket(Bucket=name)


def store_for(connect) -> PostgresSensorChunkStore:
    return PostgresSensorChunkStore(connect, table=TABLE)


def row_counts(connect) -> dict[str, int]:
    with connect() as conn:
        rows = conn.execute(
            f"SELECT (measured_at AT TIME ZONE 'UTC')::date::text, count(*) FROM {TABLE} GROUP BY 1 ORDER BY 1"
        ).fetchall()
    return dict(rows)


def test_chunks_are_listed_by_start_in_utc_days(database) -> None:
    chunks = store_for(database).list_chunks()

    assert [chunk.start for chunk in chunks] == [start for start, _ in DAYS]
    assert all(chunk.end - chunk.start == timedelta(days=1) for chunk in chunks)


def test_export_is_header_plus_rows_in_measured_at_then_id_order(database) -> None:
    store = store_for(database)
    chunk = store.list_chunks()[0]

    records = list(csv.reader(io.StringIO(store.export_csv(chunk).decode())))

    header, rows = records[0], records[1:]
    assert header == [
        "id",
        "node_id",
        "temperature",
        "humidity",
        "extra",
        "measured_at",
        "created_at",
        "zone_id",
    ]
    assert [row[5] for row in rows] == [
        "2026-10-20 01:00:00+00",
        "2026-10-20 02:00:00+00",
        "2026-10-20 03:00:00+00",
    ]
    assert rows[0][4] == '{"k": "a,b\\nc"}'


def test_export_of_a_compressed_chunk_matches_the_uncompressed_one(database) -> None:
    store = store_for(database)
    chunk = store.list_chunks()[0]
    before = store.export_csv(chunk)
    with database() as conn:
        conn.execute(f"SELECT compress_chunk(c) FROM show_chunks('{TABLE}') AS c")

    assert store.export_csv(chunk) == before


@pytest.mark.parametrize("compressed", [False, True])
def test_drop_chunk_removes_only_that_chunk(database, compressed) -> None:
    store = store_for(database)
    if compressed:
        with database() as conn:
            conn.execute(f"SELECT compress_chunk(c) FROM show_chunks('{TABLE}') AS c")
    middle = store.list_chunks()[1]

    store.drop_chunk(middle)

    assert row_counts(database) == {"2026-10-20": 3, "2026-10-22": 4, "2026-11-25": 1}
    assert [chunk.start.day for chunk in store.list_chunks()] == [20, 22, 25]


def test_drop_chunk_that_does_not_exist_raises_and_drops_nothing(database) -> None:
    store = store_for(database)
    ghost = SensorChunk(start=datetime(2026, 9, 1, tzinfo=UTC), end=datetime(2026, 9, 2, tzinfo=UTC))

    with pytest.raises(RuntimeError):
        store.drop_chunk(ghost)

    assert sum(row_counts(database).values()) == 3 + 2 + 4 + 1


def test_a_chunk_range_wider_than_one_chunk_is_refused(database) -> None:
    store = store_for(database)
    first, second = store.list_chunks()[:2]
    wide = SensorChunk(start=first.start, end=second.end)

    with pytest.raises(RuntimeError):
        store.drop_chunk(wide)

    assert sum(row_counts(database).values()) == 3 + 2 + 4 + 1


def test_the_whole_run_archives_old_chunks_and_a_rerun_is_a_no_op(database, bucket) -> None:
    client, name = bucket
    usecase = ArchiveSensorReadingsUsecase(
        store_for(database),
        S3ObjectArchive(client=client, bucket=name),
        retention=timedelta(days=30),
        clock=lambda: NOW,
    )

    first = usecase.execute()

    # 11-25 은 기한(11-01) 안쪽이라 남는다.
    assert len(first.dropped) == 3 and first.failed == []
    assert row_counts(database) == {"2026-11-25": 1}
    keys = sorted(item["Key"] for item in client.list_objects_v2(Bucket=name)["Contents"])
    assert keys == [
        "sensor_readings/2026/10/20.csv.gz",
        "sensor_readings/2026/10/21.csv.gz",
        "sensor_readings/2026/10/22.csv.gz",
    ]
    body = client.get_object(Bucket=name, Key=keys[2])["Body"].read()
    assert len(gzip.decompress(body).decode().splitlines()) == 1 + 4
    assert usecase.execute().dropped == []


def test_a_failed_drop_leaves_the_rows_and_a_rerun_overwrites_the_same_object(database, bucket) -> None:
    client, name = bucket
    real = store_for(database)

    class DropFails(PostgresSensorChunkStore):
        def drop_chunk(self, chunk) -> None:
            raise RuntimeError("drop refused")

    flaky = DropFails(database, table=TABLE)
    archive = S3ObjectArchive(client=client, bucket=name)

    failed = ArchiveSensorReadingsUsecase(
        flaky, archive, retention=timedelta(days=30), clock=lambda: NOW
    ).execute()
    assert len(failed.failed) == 3 and failed.dropped == []
    assert sum(row_counts(database).values()) == 10
    etag_before = client.head_object(Bucket=name, Key="sensor_readings/2026/10/20.csv.gz")["ContentLength"]

    ok = ArchiveSensorReadingsUsecase(
        real, archive, retention=timedelta(days=30), clock=lambda: NOW
    ).execute()

    assert len(ok.dropped) == 3
    assert (
        client.head_object(Bucket=name, Key="sensor_readings/2026/10/20.csv.gz")["ContentLength"]
        == etag_before
    )
    assert len(client.list_objects_v2(Bucket=name)["Contents"]) == 3
