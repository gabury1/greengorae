"""create runtime repository tables

Revision ID: 20260606_0002
Revises: 20260606_0001
Create Date: 2026-06-06

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260606_0002"
down_revision: Union[str, None] = "20260606_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def ts_col() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS runtime")

    op.create_table(
        "sensor_reports",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("hub_id", sa.Text(), nullable=False),
        sa.Column("node_id", sa.Text(), nullable=False),
        sa.Column("node_type", sa.Text(), nullable=False),
        sa.Column("temperature", sa.Numeric(5, 2), nullable=True),
        sa.Column("humidity", sa.Numeric(5, 2), nullable=True),
        sa.Column("lux", sa.Numeric(10, 2), nullable=True),
        sa.Column("battery_voltage", sa.Numeric(10, 3), nullable=True),
        sa.Column("ble_rssi", sa.Integer(), nullable=True),
        sa.Column("wifi_rssi", sa.Integer(), nullable=True),
        sa.Column("free_heap", sa.Integer(), nullable=True),
        sa.Column("uptime_ms", sa.BigInteger(), nullable=True),
        sa.Column("timestamp", ts_col(), nullable=False),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_runtime_sensor_reports"),
        sa.CheckConstraint("humidity is null or humidity between 0 and 100", name="ck_runtime_sensor_reports_humidity"),
        schema="runtime",
    )
    op.create_index("ix_runtime_sensor_reports_node_id", "sensor_reports", ["node_id", "id"], schema="runtime")
    op.create_index("ix_runtime_sensor_reports_hub_id", "sensor_reports", ["hub_id"], schema="runtime")

    op.create_table(
        "command_logs",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("cmd_id", sa.Integer(), nullable=False),
        sa.Column("hub_id", sa.Text(), nullable=False),
        sa.Column("target", sa.Text(), nullable=False),
        sa.Column("type", sa.Text(), nullable=False),
        sa.Column("payload", sa.Text(), nullable=False, server_default=sa.text("''")),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'pending'")),
        sa.Column("created_at", ts_col(), nullable=False),
        sa.Column("acked_at", ts_col(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_runtime_command_logs"),
        sa.CheckConstraint("status in ('pending', 'success', 'fail', 'timeout')", name="ck_runtime_command_logs_status"),
        schema="runtime",
    )
    op.create_index("ix_runtime_command_logs_hub_id", "command_logs", ["hub_id", "id"], schema="runtime")
    op.create_index(
        "ix_runtime_command_logs_ack",
        "command_logs",
        ["hub_id", "cmd_id", "status"],
        schema="runtime",
    )


def downgrade() -> None:
    op.drop_index("ix_runtime_command_logs_ack", table_name="command_logs", schema="runtime")
    op.drop_index("ix_runtime_command_logs_hub_id", table_name="command_logs", schema="runtime")
    op.drop_table("command_logs", schema="runtime")
    op.drop_index("ix_runtime_sensor_reports_hub_id", table_name="sensor_reports", schema="runtime")
    op.drop_index("ix_runtime_sensor_reports_node_id", table_name="sensor_reports", schema="runtime")
    op.drop_table("sensor_reports", schema="runtime")
