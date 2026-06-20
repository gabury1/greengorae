"""create controller_state_snapshots table

Revision ID: 20260620_0001
Revises: 20260608_0001
Create Date: 2026-06-20

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260620_0001"
down_revision: Union[str, None] = "20260608_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def uuid_col() -> sa.Uuid:
    return sa.Uuid()


def ts_col() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def check(name: str, expression: str) -> sa.CheckConstraint:
    return sa.CheckConstraint(expression, name=name)


def fk(column: str, target: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [target], name=name, ondelete="NO ACTION")


def upgrade() -> None:
    op.create_table(
        "controller_state_snapshots",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("algorithm_id", sa.Text(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("phase", sa.Text(), nullable=False),
        sa.Column("state", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            ts_col(),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_controller_state_snapshots"),
        fk("store_id", "stores.id", "fk_controller_state_snapshots_store_id_stores"),
        check(
            "ck_controller_state_snapshots_phase",
            "phase in ('PROBING', 'IDENTIFIED', 'CONTROLLING')",
        ),
    )
    op.create_index(
        "ix_controller_state_snapshots_store_algo_created",
        "controller_state_snapshots",
        ["store_id", "algorithm_id", sa.text("created_at DESC")],
    )


def downgrade() -> None:
    op.drop_index(
        "ix_controller_state_snapshots_store_algo_created",
        table_name="controller_state_snapshots",
    )
    op.drop_table("controller_state_snapshots")
