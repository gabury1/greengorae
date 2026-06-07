"""add settings update events

Revision ID: 20260607_0005
Revises: 20260607_0004
Create Date: 2026-06-07

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260607_0005"
down_revision: Union[str, None] = "20260607_0004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def uuid_col() -> sa.Uuid:
    return sa.Uuid()


def ts_col() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "settings_update_events",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.ForeignKeyConstraint(
            ["store_id"],
            ["stores.id"],
            name="fk_settings_update_events_store_id_stores",
            ondelete="NO ACTION",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_settings_update_events"),
        sa.CheckConstraint(
            "event_type in ('target_temperature_updated')",
            name="ck_settings_update_events_event_type",
        ),
    )
    op.create_index(
        "ix_settings_update_events_store_created_at",
        "settings_update_events",
        ["store_id", sa.text("created_at desc")],
    )


def downgrade() -> None:
    op.drop_index("ix_settings_update_events_store_created_at", table_name="settings_update_events")
    op.drop_table("settings_update_events")
