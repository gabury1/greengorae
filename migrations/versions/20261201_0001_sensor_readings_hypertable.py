"""sensor_readings 를 TimescaleDB hypertable 로 바꾸고 7일 지난 청크를 압축한다

Revision ID: 20261201_0001
Revises: 20261107_0001
Create Date: 2026-12-01

**왜.** 센서 보고는 노드마다 5분에 한 줄씩 끝없이 쌓이고, 읽는 쪽은 거의 최근 것만 본다.
운영 백업으로 잰 압축률(`research/2026-10-18-timescale-압축률-실측.md`)이 행당 342B → 41B 였다.

**무엇을.**
- 하루 단위 청크로 나눈다. 이미 쌓인 행도 옮긴다(`migrate_data`).
- 7일 지난 청크는 노드별로 묶어(`segmentby node_id`) 압축한다. 늦게 온 보고는 거의 없어서
  압축 뒤 쓰기는 드물다.
- 보존(오래된 청크 지우기)은 정책으로 걸지 않는다. S3 로 옮긴 뒤 행 수를 맞춰 본 청크만
  보관 작업이 지운다. 정책은 옮기기가 실패한 날에도 지운다.

**제약.** hypertable 의 유니크 인덱스에는 시간 열이 들어가야 한다. `pk (measured_at, id)` 와
`uq (node_id, measured_at)` 가 이미 그렇다. 이 표를 가리키는 FK 는 없다.
기본 인덱스(`measured_at DESC`)는 만들지 않는다. 앞머리가 같은 pk 가 이미 그 일을 한다.

**되돌리기.** hypertable 을 보통 표로 바꾸는 명령은 없다. 압축을 풀고, 보통 표를 새로 만들어
행을 옮긴 뒤 이름을 바꾸고 인덱스 · 제약을 원래 이름으로 다시 건다.
"""

from typing import Sequence, Union

from alembic import op


revision: str = "20261201_0001"
down_revision: Union[str, None] = "20261107_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
    op.execute(
        """
        SELECT create_hypertable(
            'sensor_readings',
            by_range('measured_at', INTERVAL '1 day'),
            migrate_data => true,
            create_default_indexes => false,
            if_not_exists => true
        )
        """
    )
    op.execute(
        """
        ALTER TABLE sensor_readings SET (
            timescaledb.compress,
            timescaledb.compress_segmentby = 'node_id',
            timescaledb.compress_orderby = 'measured_at DESC, id DESC'
        )
        """
    )
    op.execute("SELECT add_compression_policy('sensor_readings', INTERVAL '7 days', if_not_exists => true)")


def downgrade() -> None:
    op.execute("SELECT remove_compression_policy('sensor_readings', if_exists => true)")
    op.execute(
        """
        SELECT decompress_chunk(c, if_compressed => true)
        FROM show_chunks('sensor_readings') AS c
        """
    )
    op.execute("CREATE TABLE sensor_readings_plain (LIKE sensor_readings INCLUDING DEFAULTS INCLUDING CONSTRAINTS)")
    op.execute("INSERT INTO sensor_readings_plain SELECT * FROM sensor_readings")
    op.execute("DROP TABLE sensor_readings")
    op.execute("ALTER TABLE sensor_readings_plain RENAME TO sensor_readings")
    op.execute("ALTER TABLE sensor_readings ADD CONSTRAINT pk_sensor_readings PRIMARY KEY (measured_at, id)")
    op.execute(
        "CREATE UNIQUE INDEX uq_sensor_readings_node_measured_at ON sensor_readings (node_id, measured_at)"
    )
    op.execute(
        "CREATE INDEX ix_sensor_readings_node_measured_at ON sensor_readings (node_id, measured_at DESC, id DESC)"
    )
    op.execute("CREATE INDEX ix_sensor_readings_zone_measured_at ON sensor_readings (zone_id, measured_at DESC)")
    op.execute(
        "ALTER TABLE sensor_readings ADD CONSTRAINT fk_sensor_readings_node_id_nodes "
        "FOREIGN KEY (node_id) REFERENCES nodes (id)"
    )
    op.execute(
        "ALTER TABLE sensor_readings ADD CONSTRAINT fk_sensor_readings_zone_id_zones "
        "FOREIGN KEY (zone_id) REFERENCES zones (id)"
    )
