"""create mvp database schema

Revision ID: 20260606_0001
Revises:
Create Date: 2026-06-06

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260606_0001"
down_revision: Union[str, None] = None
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
    op.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")

    op.create_table(
        "members",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("email", sa.Text(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("phone", sa.Text(), nullable=True),
        sa.Column("birthdate", sa.Date(), nullable=True),
        sa.Column("gender", sa.Text(), nullable=True),
        sa.Column("region", sa.Text(), nullable=True),
        sa.Column("oauth_provider", sa.Text(), nullable=False),
        sa.Column("oauth_subject", sa.Text(), nullable=False),
        sa.Column("is_platform_admin", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'active'")),
        sa.Column("withdrawn_at", ts_col(), nullable=True),
        sa.Column("terms_agreed_at", ts_col(), nullable=True),
        sa.Column("privacy_agreed_at", ts_col(), nullable=True),
        sa.Column("marketing_opt_in", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_members"),
        sa.UniqueConstraint("oauth_provider", "oauth_subject", name="uq_members_oauth_identity"),
        check("ck_members_oauth_provider", "oauth_provider in ('kakao', 'naver', 'google', 'apple')"),
        check("ck_members_status", "status in ('active', 'suspended')"),
    )

    op.create_table(
        "stores",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("address", sa.Text(), nullable=False),
        sa.Column("region", sa.Text(), nullable=False),
        sa.Column("store_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'ONBOARDING'")),
        sa.Column("floor_area_m2", sa.Numeric(10, 2), nullable=True),
        sa.Column("aircon_count", sa.Integer(), nullable=False, server_default=sa.text("0")),
        sa.Column("business_hours", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_stores"),
        check("ck_stores_status", "status in ('ACTIVE', 'INACTIVE', 'ONBOARDING', 'ARCHIVED')"),
        check("ck_stores_floor_area_m2", "floor_area_m2 is null or floor_area_m2 > 0"),
        check("ck_stores_aircon_count", "aircon_count >= 0"),
    )

    op.create_table(
        "aircons",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("brand", sa.Text(), nullable=False),
        sa.Column("protocol", sa.Text(), nullable=False),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column("rated_kw", sa.Numeric(10, 2), nullable=True),
        sa.Column("install_location", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("store_id", "stores.id", "fk_aircons_store_id_stores"),
        sa.PrimaryKeyConstraint("id", name="pk_aircons"),
        sa.UniqueConstraint("store_id", "name", name="uq_aircons_store_id_name"),
        check("ck_aircons_rated_kw", "rated_kw is null or rated_kw > 0"),
        check("ck_aircons_status", "status in ('ACTIVE', 'INACTIVE', 'MAINTENANCE')"),
    )

    op.create_table(
        "hubs",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("mac_address", sa.Text(), nullable=False),
        sa.Column("firmware_version", sa.Text(), nullable=False),
        sa.Column("ip_address", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'PROVISIONING'")),
        sa.Column("last_seen_at", ts_col(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("store_id", "stores.id", "fk_hubs_store_id_stores"),
        sa.PrimaryKeyConstraint("id", name="pk_hubs"),
        sa.UniqueConstraint("mac_address", name="uq_hubs_mac_address"),
        check("ck_hubs_status", "status in ('ONLINE', 'OFFLINE', 'PROVISIONING')"),
    )

    op.create_table(
        "nodes",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("aircon_id", uuid_col(), nullable=False),
        sa.Column("hub_id", uuid_col(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("mac_address", sa.Text(), nullable=False),
        sa.Column("node_type", sa.Text(), nullable=False),
        sa.Column("firmware_version", sa.Text(), nullable=False),
        sa.Column("install_location", sa.Text(), nullable=True),
        sa.Column("install_note", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'PROVISIONING'")),
        sa.Column("last_seen_at", ts_col(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("aircon_id", "aircons.id", "fk_nodes_aircon_id_aircons"),
        fk("hub_id", "hubs.id", "fk_nodes_hub_id_hubs"),
        sa.PrimaryKeyConstraint("id", name="pk_nodes"),
        sa.UniqueConstraint("mac_address", name="uq_nodes_mac_address"),
        check("ck_nodes_node_type", "node_type in ('SENSOR_NODE', 'IR_NODE')"),
        check("ck_nodes_status", "status in ('ONLINE', 'OFFLINE', 'PROVISIONING')"),
    )
    op.create_index(
        "uq_nodes_active_aircon_type",
        "nodes",
        ["aircon_id", "node_type"],
        unique=True,
        postgresql_where=sa.text("status in ('ONLINE', 'PROVISIONING')"),
    )

    op.create_table(
        "memberships",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("member_id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("store_role", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'active'")),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("member_id", "members.id", "fk_memberships_member_id_members"),
        fk("store_id", "stores.id", "fk_memberships_store_id_stores"),
        sa.PrimaryKeyConstraint("id", name="pk_memberships"),
        sa.UniqueConstraint("member_id", "store_id", name="uq_memberships_member_id_store_id"),
        check("ck_memberships_store_role", "store_role in ('owner', 'manager', 'staff', 'viewer')"),
        check("ck_memberships_status", "status in ('active', 'archived')"),
    )
    op.create_index(
        "uq_memberships_active_owner_per_store",
        "memberships",
        ["store_id"],
        unique=True,
        postgresql_where=sa.text("store_role = 'owner' and status = 'active'"),
    )
    op.create_index(
        "uq_memberships_active_member_one_store",
        "memberships",
        ["member_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
    )

    op.create_table(
        "store_invitations",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("code_hash", sa.Text(), nullable=False),
        sa.Column("invite_role", sa.Text(), nullable=False),
        sa.Column("expires_at", ts_col(), nullable=False),
        sa.Column("revoked_at", ts_col(), nullable=True),
        sa.Column("used_at", ts_col(), nullable=True),
        sa.Column("created_by_member_id", uuid_col(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("store_id", "stores.id", "fk_store_invitations_store_id_stores"),
        fk("created_by_member_id", "members.id", "fk_store_invitations_created_by_member_id_members"),
        sa.PrimaryKeyConstraint("id", name="pk_store_invitations"),
        sa.UniqueConstraint("code_hash", name="uq_store_invitations_code_hash"),
        check("ck_store_invitations_invite_role", "invite_role in ('owner', 'manager', 'staff', 'viewer')"),
    )

    op.create_table(
        "refresh_tokens",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("member_id", uuid_col(), nullable=False),
        sa.Column("expires_at", ts_col(), nullable=False),
        sa.Column("revoked_at", ts_col(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("member_id", "members.id", "fk_refresh_tokens_member_id_members"),
        sa.PrimaryKeyConstraint("id", name="pk_refresh_tokens"),
    )
    op.create_index(
        "uq_refresh_tokens_active_member",
        "refresh_tokens",
        ["member_id"],
        unique=True,
        postgresql_where=sa.text("revoked_at is null"),
    )

    op.create_table(
        "sensor_readings",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("node_id", uuid_col(), nullable=False),
        sa.Column("temperature", sa.Numeric(5, 2), nullable=False),
        sa.Column("humidity", sa.Numeric(5, 2), nullable=True),
        sa.Column("extra", postgresql.JSONB(), nullable=True),
        sa.Column("measured_at", ts_col(), nullable=False),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("node_id", "nodes.id", "fk_sensor_readings_node_id_nodes"),
        sa.PrimaryKeyConstraint("measured_at", "id", name="pk_sensor_readings"),
        check("ck_sensor_readings_humidity", "humidity is null or humidity between 0 and 100"),
    )
    op.create_index(
        "ix_sensor_readings_node_measured_at",
        "sensor_readings",
        ["node_id", sa.text("measured_at desc")],
    )

    op.create_table(
        "device_status_logs",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("device_type", sa.Text(), nullable=False),
        sa.Column("device_id", uuid_col(), nullable=False),
        sa.Column("battery_level", sa.Integer(), nullable=True),
        sa.Column("rssi", sa.Integer(), nullable=False),
        sa.Column("uptime_seconds", sa.Integer(), nullable=False),
        sa.Column("free_heap", sa.Integer(), nullable=True),
        sa.Column("is_online", sa.Boolean(), nullable=False),
        sa.Column("recorded_at", ts_col(), nullable=False),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("recorded_at", "id", name="pk_device_status_logs"),
        check("ck_device_status_logs_device_type", "device_type in ('HUB', 'SENSOR_NODE', 'IR_NODE')"),
        check("ck_device_status_logs_battery_level", "battery_level is null or battery_level between 0 and 100"),
        check("ck_device_status_logs_uptime_seconds", "uptime_seconds >= 0"),
        check("ck_device_status_logs_free_heap", "free_heap is null or free_heap >= 0"),
    )
    op.create_index(
        "ix_device_status_logs_device_recorded_at",
        "device_status_logs",
        ["device_type", "device_id", sa.text("recorded_at desc")],
    )

    op.create_table(
        "weather_readings",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("region", sa.Text(), nullable=False),
        sa.Column("temperature", sa.Numeric(5, 2), nullable=False),
        sa.Column("humidity", sa.Numeric(5, 2), nullable=True),
        sa.Column("extra", postgresql.JSONB(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("measured_at", ts_col(), nullable=False),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("measured_at", "id", name="pk_weather_readings"),
        check("ck_weather_readings_humidity", "humidity is null or humidity between 0 and 100"),
    )
    op.create_index(
        "ix_weather_readings_region_measured_at",
        "weather_readings",
        ["region", sa.text("measured_at desc")],
    )

    for table_name, time_column in (
        ("sensor_readings", "measured_at"),
        ("device_status_logs", "recorded_at"),
        ("weather_readings", "measured_at"),
    ):
        op.execute(
            f"SELECT create_hypertable('{table_name}', '{time_column}', if_not_exists => TRUE)"
        )

    op.create_table(
        "control_policies",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("aircon_id", uuid_col(), nullable=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("mode", sa.Text(), nullable=False, server_default=sa.text("'AUTO_CONTROL'")),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("min_target_temp", sa.Numeric(5, 2), nullable=False),
        sa.Column("max_target_temp", sa.Numeric(5, 2), nullable=False),
        sa.Column("default_target_temp", sa.Numeric(5, 2), nullable=False),
        sa.Column("temperature_deadband_c", sa.Numeric(5, 2), nullable=False),
        sa.Column("min_command_interval_seconds", sa.Integer(), nullable=False),
        sa.Column("business_hours_only", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("parameters", postgresql.JSONB(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("store_id", "stores.id", "fk_control_policies_store_id_stores"),
        fk("aircon_id", "aircons.id", "fk_control_policies_aircon_id_aircons"),
        sa.PrimaryKeyConstraint("id", name="pk_control_policies"),
        check("ck_control_policies_mode", "mode in ('AUTO_CONTROL', 'MONITOR_ONLY')"),
        check("ck_control_policies_status", "status in ('ACTIVE', 'INACTIVE', 'ARCHIVED')"),
        check("ck_control_policies_temp_order", "min_target_temp <= default_target_temp and default_target_temp <= max_target_temp"),
        check("ck_control_policies_deadband", "temperature_deadband_c > 0"),
        check("ck_control_policies_min_interval", "min_command_interval_seconds >= 0"),
    )
    op.create_index(
        "uq_control_policies_active_store_default",
        "control_policies",
        ["store_id"],
        unique=True,
        postgresql_where=sa.text("aircon_id is null and status = 'ACTIVE'"),
    )
    op.create_index(
        "uq_control_policies_active_aircon",
        "control_policies",
        ["aircon_id"],
        unique=True,
        postgresql_where=sa.text("aircon_id is not null and status = 'ACTIVE'"),
    )

    op.create_table(
        "comfort_feedback",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("member_id", uuid_col(), nullable=False),
        sa.Column("feedback_type", sa.Text(), nullable=False),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("store_id", "stores.id", "fk_comfort_feedback_store_id_stores"),
        fk("member_id", "members.id", "fk_comfort_feedback_member_id_members"),
        sa.PrimaryKeyConstraint("id", name="pk_comfort_feedback"),
        check("ck_comfort_feedback_feedback_type", "feedback_type in ('TOO_HOT', 'TOO_COLD', 'PAUSE_AUTOMATION')"),
    )

    op.create_table(
        "dashboard_ac_control_requests",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("aircon_id", uuid_col(), nullable=False),
        sa.Column("member_id", uuid_col(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("store_id", "stores.id", "fk_dashboard_ac_control_requests_store_id_stores"),
        fk("aircon_id", "aircons.id", "fk_dashboard_ac_control_requests_aircon_id_aircons"),
        fk("member_id", "members.id", "fk_dashboard_ac_control_requests_member_id_members"),
        sa.PrimaryKeyConstraint("id", name="pk_dashboard_ac_control_requests"),
    )

    op.create_table(
        "control_decisions",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("aircon_id", uuid_col(), nullable=False),
        sa.Column("policy_id", uuid_col(), nullable=False),
        sa.Column("cycle_at", ts_col(), nullable=False),
        sa.Column("input_indoor_temp", sa.Numeric(5, 2), nullable=False),
        sa.Column("input_outdoor_temp", sa.Numeric(5, 2), nullable=True),
        sa.Column("input_humidity", sa.Numeric(5, 2), nullable=True),
        sa.Column("target_temp", sa.Numeric(5, 2), nullable=False),
        sa.Column("decided_action", sa.Text(), nullable=False),
        sa.Column("decided_temp", sa.Numeric(5, 2), nullable=True),
        sa.Column("reasoning", postgresql.JSONB(), nullable=False),
        sa.Column("command_issued", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("store_id", "stores.id", "fk_control_decisions_store_id_stores"),
        fk("aircon_id", "aircons.id", "fk_control_decisions_aircon_id_aircons"),
        fk("policy_id", "control_policies.id", "fk_control_decisions_policy_id_control_policies"),
        sa.PrimaryKeyConstraint("id", name="pk_control_decisions"),
        check("ck_control_decisions_input_humidity", "input_humidity is null or input_humidity between 0 and 100"),
        check("ck_control_decisions_action", "decided_action in ('MAINTAIN', 'COOL_ON', 'COOL_OFF', 'ADJUST_TEMP')"),
        check("ck_control_decisions_decided_temp", "decided_action != 'ADJUST_TEMP' or decided_temp is not null"),
    )

    op.create_table(
        "device_commands",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("decision_id", uuid_col(), nullable=True),
        sa.Column("aircon_id", uuid_col(), nullable=True),
        sa.Column("node_id", uuid_col(), nullable=True),
        sa.Column("hub_id", uuid_col(), nullable=True),
        sa.Column("member_id", uuid_col(), nullable=True),
        sa.Column("command_type", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'PENDING'")),
        sa.Column("sent_at", ts_col(), nullable=True),
        sa.Column("acked_at", ts_col(), nullable=True),
        sa.Column("expires_at", ts_col(), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        fk("decision_id", "control_decisions.id", "fk_device_commands_decision_id_control_decisions"),
        fk("aircon_id", "aircons.id", "fk_device_commands_aircon_id_aircons"),
        fk("node_id", "nodes.id", "fk_device_commands_node_id_nodes"),
        fk("hub_id", "hubs.id", "fk_device_commands_hub_id_hubs"),
        fk("member_id", "members.id", "fk_device_commands_member_id_members"),
        sa.PrimaryKeyConstraint("id", name="pk_device_commands"),
        check("ck_device_commands_command_type", "command_type in ('IR_SEND', 'IR_TIMING', 'SET_INTERVAL', 'RESET_NODE', 'TEST', 'HUB_STATUS')"),
        check("ck_device_commands_source", "source in ('AUTO', 'MANUAL', 'SYSTEM')"),
        check("ck_device_commands_status", "status in ('PENDING', 'SENT', 'ACKED', 'FAILED', 'EXPIRED')"),
        check("ck_device_commands_sent_at", "status not in ('SENT', 'ACKED') or sent_at is not null"),
        check("ck_device_commands_acked_at", "status != 'ACKED' or acked_at is not null"),
        check("ck_device_commands_auto_source", "source != 'AUTO' or decision_id is not null"),
        check("ck_device_commands_manual_source", "source != 'MANUAL' or member_id is not null"),
        check("ck_device_commands_ir_target", "command_type not in ('IR_SEND', 'IR_TIMING') or aircon_id is not null"),
        check("ck_device_commands_node_target", "command_type not in ('SET_INTERVAL', 'RESET_NODE', 'TEST') or node_id is not null"),
        check("ck_device_commands_hub_target", "command_type != 'HUB_STATUS' or hub_id is not null"),
    )

    op.create_index("ix_comfort_feedback_store_created_at", "comfort_feedback", ["store_id", sa.text("created_at desc")])
    op.create_index(
        "ix_dashboard_ac_control_requests_store_created_at",
        "dashboard_ac_control_requests",
        ["store_id", sa.text("created_at desc")],
    )
    op.create_index(
        "ix_control_decisions_aircon_cycle_at",
        "control_decisions",
        ["aircon_id", sa.text("cycle_at desc")],
    )
    op.create_index("ix_device_commands_decision_id", "device_commands", ["decision_id"])
    op.create_index(
        "ix_device_commands_aircon_created_at",
        "device_commands",
        ["aircon_id", sa.text("created_at desc")],
    )


def downgrade() -> None:
    op.drop_index("ix_device_commands_aircon_created_at", table_name="device_commands")
    op.drop_index("ix_device_commands_decision_id", table_name="device_commands")
    op.drop_index("ix_control_decisions_aircon_cycle_at", table_name="control_decisions")
    op.drop_index("ix_dashboard_ac_control_requests_store_created_at", table_name="dashboard_ac_control_requests")
    op.drop_index("ix_comfort_feedback_store_created_at", table_name="comfort_feedback")

    for table_name in (
        "device_commands",
        "control_decisions",
        "dashboard_ac_control_requests",
        "comfort_feedback",
        "control_policies",
        "weather_readings",
        "device_status_logs",
        "sensor_readings",
        "refresh_tokens",
        "store_invitations",
        "memberships",
        "nodes",
        "hubs",
        "aircons",
        "stores",
        "members",
    ):
        op.drop_table(table_name)
