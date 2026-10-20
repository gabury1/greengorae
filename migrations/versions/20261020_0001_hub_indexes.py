"""nodes.hub_id · hubs.store_id 에 인덱스를 건다

Revision ID: 20261020_0001
Revises: 20261019_0001
Create Date: 2026-10-20

**왜.** 두 컬럼 모두 인덱스가 없어 조회마다 테이블을 끝까지 훑는다.

    ix_nodes_hub_id    (hub_id)
    ix_hubs_store_id   (store_id)

- 허브 밑 노드 조회(화이트리스트 발행의 `list_member_macs` · 허브 해제의 `unpair_all`)와
  허브 목록 · 상세가 허브마다 노드 수를 세는 서브쿼리가 `nodes.hub_id` 로 찾는다. 노드
  테이블은 매장 수만큼 커지는데 한 허브의 노드는 몇 개뿐이다.
- 매장의 허브 목록(`PostgresHubRepository.find_all`)과 매장 화면 조인이 `hubs.store_id`
  로 찾는다.

**`CONCURRENTLY` · `IF NOT EXISTS` 로 건다.** 까닭은 `20261019_0001` 과 같다 — 빌드 중
쓰기를 막지 않고, 두 번째에서 끊겨도 다시 돌 수 있다. 빌드가 중간에 실패해 `INVALID` 로
남은 인덱스는 다시 돌기 전에 지운다(`20261019_0001` 머리말의 조회문).
"""

from typing import Sequence, Union

from alembic import op


revision: str = "20261020_0001"
down_revision: Union[str, None] = "20261019_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


_NODES_HUB_INDEX = "ix_nodes_hub_id"
_HUBS_STORE_INDEX = "ix_hubs_store_id"


def upgrade() -> None:
    with op.get_context().autocommit_block():
        op.create_index(_NODES_HUB_INDEX, "nodes", ["hub_id"], postgresql_concurrently=True, if_not_exists=True)
        op.create_index(_HUBS_STORE_INDEX, "hubs", ["store_id"], postgresql_concurrently=True, if_not_exists=True)


def downgrade() -> None:
    with op.get_context().autocommit_block():
        op.drop_index(_HUBS_STORE_INDEX, table_name="hubs", postgresql_concurrently=True, if_exists=True)
        op.drop_index(_NODES_HUB_INDEX, table_name="nodes", postgresql_concurrently=True, if_exists=True)
