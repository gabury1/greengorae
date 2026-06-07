"""make hubs.store_id and nodes.aircon_id nullable for device registration flow

Revision ID: 20260608_0001
Revises: 20260606_0003
Create Date: 2026-06-08

hubs.store_id nullable: hub connects via MQTT before store assignment.
nodes.aircon_id nullable: node exists on hub before aircon pairing.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260608_0001"
down_revision: Union[str, None] = "20260606_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.alter_column("hubs", "store_id", existing_type=sa.Uuid(), nullable=True)
    op.alter_column("nodes", "aircon_id", existing_type=sa.Uuid(), nullable=True)

    op.drop_index("uq_nodes_active_aircon_type", table_name="nodes")
    op.create_index(
        "uq_nodes_active_aircon_type",
        "nodes",
        ["aircon_id", "node_type"],
        unique=True,
        postgresql_where=sa.text(
            "aircon_id is not null and status in ('ONLINE', 'PROVISIONING')"
        ),
    )


def downgrade() -> None:
    op.drop_index("uq_nodes_active_aircon_type", table_name="nodes")
    op.create_index(
        "uq_nodes_active_aircon_type",
        "nodes",
        ["aircon_id", "node_type"],
        unique=True,
        postgresql_where=sa.text("status in ('ONLINE', 'PROVISIONING')"),
    )

    op.alter_column("nodes", "aircon_id", existing_type=sa.Uuid(), nullable=False)
    op.alter_column("hubs", "store_id", existing_type=sa.Uuid(), nullable=False)
