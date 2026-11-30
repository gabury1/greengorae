"""TimescaleDB 로 `SensorChunkStore` 포트를 구현하는 어댑터. 청크 목록 · COPY · 청크 하나 지우기.

SQLAlchemy 를 거치지 않고 psycopg 연결을 직접 쓴다 — `COPY ... TO STDOUT` 은 드라이버의 복사 API 로만
받을 수 있다. 연결은 호출마다 열고 닫는다(하루 한 번 도는 작업이라 풀이 필요 없다).
"""

from collections.abc import Callable

import psycopg
from psycopg import sql

from app.core.ports.contracts.sensor_chunk import SensorChunk
from app.core.ports.external.sensor_chunk_store import SensorChunkStore


class PostgresSensorChunkStore(SensorChunkStore):
    """hypertable 하나에 묶인 어댑터. 표 이름은 설정이 아니라 조립이 정한다(테스트가 자기 표를 쓴다)."""

    def __init__(
        self,
        connect: Callable[[], psycopg.Connection],
        *,
        table: str = "sensor_readings",
        schema: str = "public",
    ):
        self.connect = connect
        self.table = table
        self.schema = schema

    def list_chunks(self) -> list[SensorChunk]:
        query = (
            "SELECT range_start, range_end FROM timescaledb_information.chunks "
            "WHERE hypertable_schema = %s AND hypertable_name = %s ORDER BY range_start"
        )
        with self.connect() as conn:
            conn.execute("SET TIME ZONE 'UTC'")
            rows = conn.execute(query, (self.schema, self.table)).fetchall()
        return [SensorChunk(start=start, end=end) for start, end in rows]

    def export_csv(self, chunk: SensorChunk) -> bytes:
        # CSV 의 시각 글자는 세션 시간대를 따른다. UTC 로 못박아 어느 서버에서 돌려도 같은 파일이 나온다.
        statement = sql.SQL(
            "COPY (SELECT * FROM {table} WHERE measured_at >= %s AND measured_at < %s "
            "ORDER BY measured_at, id) TO STDOUT WITH CSV HEADER"
        ).format(table=sql.Identifier(self.schema, self.table))
        out = bytearray()
        with self.connect() as conn:
            conn.execute("SET TIME ZONE 'UTC'")
            with conn.cursor() as cur:
                with cur.copy(statement, (chunk.start, chunk.end)) as copy:
                    for block in copy:
                        out += block
        return bytes(out)

    def drop_chunk(self, chunk: SensorChunk, *, expected_rows: int) -> None:
        # 한 트랜잭션이다: 청크 표를 쓰기 막고 → 행 수를 다시 세고 → 같을 때만 지운다. 예외로 나가면 연결의
        # `with` 가 되돌려 잠금도 풀린다.
        # SHARE ROW EXCLUSIVE 는 INSERT · UPDATE · DELETE 가 거는 ROW EXCLUSIVE 와 충돌하고 읽기(ACCESS SHARE)는
        # 막지 않는다. 압축된 청크도 쓰기는 이 청크 표로 들어오므로 같은 잠금이 막는다(통합 테스트).
        # `drop_chunks` 는 범위가 [newer_than, older_than] 안에 통째로 들어오는 청크를 지운다. 범위를 그 청크의
        # 경계에 맞추면 이웃 청크는 걸치지 못한다.
        relation = sql.Identifier(self.schema, self.table)
        with self.connect() as conn:
            conn.execute("SET LOCAL lock_timeout = '30s'")
            found = conn.execute(
                "SELECT chunk_schema, chunk_name FROM timescaledb_information.chunks "
                "WHERE hypertable_schema = %s AND hypertable_name = %s AND range_start = %s AND range_end = %s",
                (self.schema, self.table, chunk.start, chunk.end),
            ).fetchall()
            if len(found) != 1:
                raise RuntimeError(f"범위가 맞는 청크가 {len(found)}개다: {chunk.start.isoformat()}")
            chunk_table = sql.Identifier(*found[0])
            conn.execute(sql.SQL("LOCK TABLE {} IN SHARE ROW EXCLUSIVE MODE").format(chunk_table))
            counted = conn.execute(
                sql.SQL("SELECT count(*) FROM {} WHERE measured_at >= %s AND measured_at < %s").format(
                    relation
                ),
                (chunk.start, chunk.end),
            ).fetchone()[0]
            if counted != expected_rows:
                raise RuntimeError(f"행 수 불일치: 올린 {expected_rows}, DB {counted}")
            dropped = conn.execute(
                "SELECT drop_chunks(%s::regclass, older_than => %s, newer_than => %s)",
                (relation.as_string(conn), chunk.end, chunk.start),
            ).fetchall()
            if len(dropped) != 1:
                raise RuntimeError(
                    f"청크 하나를 지우려 했는데 {len(dropped)}개가 잡혔다: {chunk.start.isoformat()}"
                )
