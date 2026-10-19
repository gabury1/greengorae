"""nodes.aircon_id · device_commands ACK 매칭에 인덱스를 건다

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


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(_COMMANDS_ACK_INDEX, table_name="device_commands", postgresql_concurrently=True)
        op.drop_index(_NODES_AIRCON_INDEX, table_name="nodes", postgresql_concurrently=True)
