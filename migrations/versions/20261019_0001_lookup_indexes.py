"""nodes.aircon_id · device_commands ACK 매칭에 인덱스를 걸고, 센서 최신값 인덱스에 id 를 더한다

Revision ID: 20261019_0001
Revises: 20261002_0001
Create Date: 2026-10-19

**왜.** 두 조회가 부를 때마다 테이블을 끝까지 훑는다.

    ix_nodes_aircon_id                    (aircon_id)
    ix_device_commands_hub_mqtt_cmd_id    (hub_id, (payload ->> 'mqtt_cmd_id'))

- 틱 · 수동 제어의 대상 조회(`get_manual_control_target`)가 에어컨에서 `nodes.aircon_id` 로
  노드를 찾는다. 부분 유니크 `uq_nodes_active_aircon_type` 은 status 조건이 붙어 있어
  status 를 거르지 않는 이 조인이 못 탄다.
- 허브의 ACK 를 명령에 맞추는 `find_latest` 가 `(hub_id, payload ->> 'mqtt_cmd_id')` 로
  찾는다. 이 식 그대로의 표현식 인덱스라야 탄다 — 쿼리 쪽도 키를 리터럴로 내보낸다
  (`PostgresDeviceCommandRepository.find_latest`).

**센서 최신값 인덱스에 `id desc` 를 더한다.**

    ix_sensor_readings_node_measured_at   (node_id, measured_at desc)  →  (node_id, measured_at desc, id desc)

노드마다 최신 한 건을 고르는 LATERAL(`latest_reading_of_node`)은 `measured_at desc, id desc`
로 정렬한다. 인덱스가 `measured_at` 까지만 담으면 정렬을 끝까지 맞춰 주는 것은 PK
`(measured_at, id)` 뿐이라, 플래너가 PK 를 역방향으로 훑으며 `node_id` 를 거르는 쪽을 고를 수
있다 — 오래 보고가 없는 노드면 테이블 끝까지 간다(빈 DB 에서 `test_screen_query_plans_db`
가 그 플랜을 잡았다). 같은 이름을 지키려고 새 정의를 임시 이름으로 세우고, 옛 것을 지운 뒤
이름을 바꾼다. 그 사이에도 둘 중 하나는 늘 서 있다.

**이름은 손으로 적는다.** 명명 규칙(`ix_%(table_name)s_%(column_0_label)s`)은 첫 컬럼만
보고, 표현식에는 라벨이 없다.

**`CONCURRENTLY` 로 건다.** 일반 `CREATE INDEX` 는 빌드 내내 테이블 쓰기를 막는다 — 지금
운영 테이블은 작지만 매장이 늘어도 같은 마이그레이션을 쓴다. `CONCURRENTLY` 는 트랜잭션
안에서 못 돌아서 `autocommit_block` 안에 둔다(그 블록 앞의 트랜잭션은 거기서 커밋된다).

**다시 돌 수 있게 `IF NOT EXISTS` 로 건다.** 블록 안에서 인덱스가 하나씩 커밋돼, 두 번째가
실패하면 첫 인덱스는 서 있는데 리비전은 안 올라간다. 다시 upgrade 하면 서 있는 것은 건너뛰고
나머지를 건다.

NOTE **빌드가 중간에 실패한 인덱스는 `INVALID` 로 남는다.** `IF NOT EXISTS` 는 그것도 「있다」로
보고 건너뛰어, 그대로 다시 돌면 쓸모없는 인덱스를 둔 채 리비전만 오른다. 다시 돌기 전에
`INVALID` 인 것만 지운다:
    select c.relname from pg_index i join pg_class c on c.oid = i.indexrelid where not i.indisvalid;
    drop index concurrently if exists <그 이름>;
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20261019_0001"
down_revision: Union[str, None] = "20261002_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_NODES_AIRCON_INDEX = "ix_nodes_aircon_id"
_COMMANDS_ACK_INDEX = "ix_device_commands_hub_mqtt_cmd_id"
_SENSOR_LATEST_INDEX = "ix_sensor_readings_node_measured_at"
_SENSOR_LATEST_BUILDING = "ix_sensor_readings_node_measured_at_rebuild"


def _rebuild_sensor_latest_index(columns: list) -> None:
    """`_SENSOR_LATEST_INDEX` 를 `columns` 로 다시 세운다. 임시 이름으로 세우고 옛 것을 지운 뒤 이름을 바꾼다.

    autocommit_block 안에서 부른다. 중간에 끊겨도 다시 돌면 서 있는 임시 인덱스는 건너뛰고 이어 간다.
    """
    op.create_index(
        _SENSOR_LATEST_BUILDING, "sensor_readings", columns, postgresql_concurrently=True, if_not_exists=True
    )
    op.drop_index(
        _SENSOR_LATEST_INDEX, table_name="sensor_readings", postgresql_concurrently=True, if_exists=True
    )
    op.execute(f"ALTER INDEX IF EXISTS {_SENSOR_LATEST_BUILDING} RENAME TO {_SENSOR_LATEST_INDEX}")


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(
            _NODES_AIRCON_INDEX, "nodes", ["aircon_id"], postgresql_concurrently=True, if_not_exists=True
        )
        op.create_index(
            _COMMANDS_ACK_INDEX,
            "device_commands",
            ["hub_id", sa.text("(payload ->> 'mqtt_cmd_id')")],
            postgresql_concurrently=True,
            if_not_exists=True,
        )
        _rebuild_sensor_latest_index(["node_id", sa.text("measured_at desc"), sa.text("id desc")])


def downgrade() -> None:
    with op.get_context().autocommit_block():
        _rebuild_sensor_latest_index(["node_id", sa.text("measured_at desc")])
        op.drop_index(_COMMANDS_ACK_INDEX, table_name="device_commands", postgresql_concurrently=True)
        op.drop_index(_NODES_AIRCON_INDEX, table_name="nodes", postgresql_concurrently=True)
