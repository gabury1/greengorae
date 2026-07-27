from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
import sys

from sqlalchemy import create_engine, inspect, text

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.common.config import Settings


EXPECTED_TABLES = {
    "members",
    "stores",
    "aircons",
    "hubs",
    "nodes",
    "memberships",
    "store_invitations",
    "refresh_tokens",
    "sensor_readings",
    "device_status_logs",
    "weather_readings",
    "control_policies",
    "comfort_feedback",
    "dashboard_ac_control_requests",
    "control_decisions",
    "device_commands",
}

EXPECTED_RUNTIME_TABLES = {
    "sensor_reports",
    "command_logs",
}

EXPECTED_INDEXES = {
    "nodes": {"uq_nodes_active_aircon_type"},
    "memberships": {
        "uq_memberships_active_member_one_store",
        "uq_memberships_member_id_store_id",
    },
    "refresh_tokens": {"uq_refresh_tokens_active_member"},
    "control_policies": {
        "uq_control_policies_active_store_default",
        "uq_control_policies_active_aircon",
    },
}

FORBIDDEN_INDEXES = {
    # 둘 다 "한 줄만 허용"으로 운영 현실을 막던 제약이라 철거됐다. 다시 생기면 실패시킨다.
    #   uq_memberships_active_owner_per_store   — 매장당 활성 owner 1명 (20260709_0002)
    #   uq_memberships_active_member_one_store  — 회원당 활성 매장 1곳 (20260728_0001)
    "memberships": {
        "uq_memberships_active_owner_per_store",
        "uq_memberships_active_member_one_store",
    },
}

EXPECTED_RUNTIME_INDEXES = {
    "sensor_reports": {"ix_runtime_sensor_reports_node_id", "ix_runtime_sensor_reports_hub_id"},
    "command_logs": {
        "ix_runtime_command_logs_hub_id",
        "ix_runtime_command_logs_ack",
        "uq_runtime_command_logs_pending_ack_key",
    },
}

EXPECTED_PRIMARY_KEYS = {
    "sensor_readings": ["measured_at", "id"],
    "device_status_logs": ["recorded_at", "id"],
    "weather_readings": ["measured_at", "id"],
}

EXPECTED_NULLABILITY = {
    ("nodes", "name"): True,
    ("store_invitations", "created_by_member_id"): True,
    ("members", "withdrawn_at"): True,
    ("members", "email"): True,
    ("dashboard_ac_control_requests", "payload"): False,
    ("control_decisions", "reasoning"): False,
}

ALLOWED_NON_NO_ACTION_FKS = {
    "fk_work_order_devices_hub_id_hubs",
    "fk_work_order_devices_node_id_nodes",
    "fk_work_order_devices_work_order_id",
}

EXPECTED_EXACT_COLUMNS = {
    "comfort_feedback": {
        "id",
        "store_id",
        "member_id",
        "feedback_type",
        "created_at",
    },
    "dashboard_ac_control_requests": {
        "id",
        "store_id",
        "aircon_id",
        "member_id",
        "payload",
        "created_at",
    },
}

EXPECTED_RUNTIME_EXACT_COLUMNS = {
    "sensor_reports": {
        "id",
        "hub_id",
        "node_id",
        "node_type",
        "temperature",
        "humidity",
        "lux",
        "battery_voltage",
        "ble_rssi",
        "wifi_rssi",
        "free_heap",
        "uptime_ms",
        "timestamp",
        "created_at",
    },
    "command_logs": {
        "id",
        "cmd_id",
        "hub_id",
        "target",
        "type",
        "payload",
        "status",
        "created_at",
        "acked_at",
    },
}


def assert_empty(label: str, values: Iterable[str]) -> None:
    values = sorted(values)
    if values:
        raise AssertionError(f"{label}: {', '.join(values)}")


def main() -> None:
    engine = create_engine(Settings().database_url)

    with engine.connect() as connection:
        inspector = inspect(connection)

        tables = set(inspector.get_table_names(schema="public"))
        assert_empty("missing tables", EXPECTED_TABLES - tables)

        runtime_tables = set(inspector.get_table_names(schema="runtime"))
        assert_empty("missing runtime tables", EXPECTED_RUNTIME_TABLES - runtime_tables)

        for table_name, expected_columns in EXPECTED_EXACT_COLUMNS.items():
            actual_columns = {column["name"] for column in inspector.get_columns(table_name)}
            assert_empty(f"{table_name} unexpected columns", actual_columns - expected_columns)
            assert_empty(f"{table_name} missing columns", expected_columns - actual_columns)

        for table_name, expected_columns in EXPECTED_RUNTIME_EXACT_COLUMNS.items():
            actual_columns = {column["name"] for column in inspector.get_columns(table_name, schema="runtime")}
            assert_empty(f"runtime.{table_name} unexpected columns", actual_columns - expected_columns)
            assert_empty(f"runtime.{table_name} missing columns", expected_columns - actual_columns)

        for table_name, expected_columns in EXPECTED_PRIMARY_KEYS.items():
            actual_columns = inspector.get_pk_constraint(table_name)["constrained_columns"]
            if actual_columns != expected_columns:
                raise AssertionError(
                    f"{table_name} primary key mismatch: expected {expected_columns}, got {actual_columns}"
                )

        for table_name, expected_index_names in EXPECTED_INDEXES.items():
            actual_index_names = {index["name"] for index in inspector.get_indexes(table_name)}
            assert_empty(f"{table_name} missing indexes", expected_index_names - actual_index_names)

        for table_name, forbidden_index_names in FORBIDDEN_INDEXES.items():
            actual_index_names = {index["name"] for index in inspector.get_indexes(table_name)}
            assert_empty(f"{table_name} forbidden indexes", actual_index_names & forbidden_index_names)

        for table_name, expected_index_names in EXPECTED_RUNTIME_INDEXES.items():
            actual_index_names = {index["name"] for index in inspector.get_indexes(table_name, schema="runtime")}
            assert_empty(f"runtime.{table_name} missing indexes", expected_index_names - actual_index_names)

        for table_name, column_name in EXPECTED_NULLABILITY:
            columns = {column["name"]: column for column in inspector.get_columns(table_name)}
            expected_nullable = EXPECTED_NULLABILITY[(table_name, column_name)]
            actual_nullable = columns[column_name]["nullable"]
            if actual_nullable is not expected_nullable:
                raise AssertionError(
                    f"{table_name}.{column_name} nullable mismatch: "
                    f"expected {expected_nullable}, got {actual_nullable}"
                )

        non_no_action_fks = set(connection.execute(
            text(
                """
                select conname
                from pg_constraint
                where contype = 'f'
                  and connamespace = 'public'::regnamespace
                  and confdeltype != 'a'
                """
            )
        ).scalars())
        assert_empty(
            "foreign keys not using ON DELETE NO ACTION",
            non_no_action_fks - ALLOWED_NON_NO_ACTION_FKS,
        )

    print("db schema smoke test passed")


if __name__ == "__main__":
    main()
