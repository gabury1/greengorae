"""nodes.hub_id 를 nullable 로 연다 — 배치가 없는 노드를 표현하기 위해서다

Revision ID: 20260922_0001
Revises: 20260921_0003
Create Date: 2026-09-22

`devices` 는 물건이 존재한다는 정본이고, `nodes.hub_id` 는 그 물건이 지금 어느 허브
밑에 배치됐는지를 담는다. 배치가 없으면(한 번도 안 붙었거나, 붙었다가 떼어졌으면)
`hub_id` 가 비어 있는 것이 정확한 표현이다 — 그 물건을 나타내는 `nodes` 행 자체를
지우면 리딩·명령 이력을 참조하는 FK 가 갈 곳을 잃는다.

FK(`fk_nodes_hub_id_hubs`)는 NULL 을 그대로 허용하므로 손대지 않는다. `nodes` 를
참조하는 다른 제약(`uq_nodes_active_aircon_type` 등)도 `hub_id` 를 안 본다.

되돌릴 때 NULL 행이 있으면 `ALTER COLUMN ... SET NOT NULL` 이 그 자체로 실패한다
(Postgres 표준 동작) — 행을 지우거나 값을 지어내 조용히 통과시키지 않는다.

**`hub_id` 가 비면 `aircon_id` 도 비어야 한다.** 에어컨 페어링은 허브를 거쳐 명령이
나가는 관계라, 배치가 없는 노드가 페어링만 남아 있으면 그 페어링은 어디로도 명령을
못 내는 죽은 상태다. CHECK `ck_nodes_aircon_requires_hub`
(`aircon_id IS NULL OR hub_id IS NOT NULL`)로 그 조합을 막는다. 되돌리기
(`NodeRepository.detach`)가 `hub_id`·`aircon_id` 를 한 UPDATE 로 함께 비우므로 정상
경로는 이 제약에 안 걸린다.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260922_0001"
down_revision: Union[str, None] = "20260921_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CHECK_AIRCON_REQUIRES_HUB = "ck_nodes_aircon_requires_hub"


def upgrade() -> None:
    op.alter_column("nodes", "hub_id", existing_type=sa.Uuid(), nullable=True)
    op.create_check_constraint(_CHECK_AIRCON_REQUIRES_HUB, "nodes", "aircon_id IS NULL OR hub_id IS NOT NULL")


def downgrade() -> None:
    op.drop_constraint(_CHECK_AIRCON_REQUIRES_HUB, "nodes", type_="check")
    op.alter_column("nodes", "hub_id", existing_type=sa.Uuid(), nullable=False)
