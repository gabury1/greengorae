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
    "zones",
    "devices",
    "hubs",
    "nodes",
    "memberships",
    "store_invitations",
    "refresh_tokens",
    "sensor_readings",
    "control_policies",
    "comfort_feedback",
    "device_commands",
}

EXPECTED_RUNTIME_TABLES = {
    "command_logs",
}

EXPECTED_INDEXES = {
    "nodes": {"uq_nodes_active_aircon_type"},
    "zones": {
        # 매장 안에서 존 이름은 하나 — `lower(name)` 부분 UNIQUE(ACTIVE 만). 이게 없으면
        # 같은 이름 존이 둘 생기고 사람이 어느 쪽을 제어했는지 못 가른다.
        "uq_zones_store_id_name",
        "ix_zones_store_id",
    },
    # 존 하나를 소속 에어컨으로 펼치는 경로. FK 인덱스는 Postgres 가 자동 생성하지 않는다.
    "aircons": {"ix_aircons_zone"},
    # "이 존에 최근 뭐가 왔나" 를 위한 `(zone_id, created_at DESC)`. 그 질의는 아직 없고,
    # 여기서 재는 것은 인덱스가 실제로 붙었느냐다 — 서는 날 정렬 방향이 같아야 별도 정렬
    # 없이 앞머리만 읽고 끝난다.
    "comfort_feedback": {"ix_comfort_feedback_zone_created"},
    # 존의 센서 기록을 최근 것부터 읽는 `(zone_id, measured_at DESC)`. 없으면 존 축 기간
    # 조회와 존 삭제의 귀속 해제가 센서 기록 전체를 훑는다.
    "sensor_readings": {"ix_sensor_readings_zone_measured_at"},
    "devices": {
        # 지금 값이 없는 칸이지만 UNIQUE 는 건다 — 대장의 시리얼은 물건마다 하나다.
        "uq_devices_serial_no",
        # 복합 FK(`nodes`·`hubs` → devices)의 참조 대상. 이게 없으면 "종류 일치"를
        # DB 가 강제하던 FK 둘이 통째로 못 선다.
        "uq_devices_mac_address_device_type",
    },
    "memberships": {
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
    "command_logs": {
        "ix_runtime_command_logs_hub_id",
        "ix_runtime_command_logs_ack",
        "uq_runtime_command_logs_pending_ack_key",
    },
}

EXPECTED_PRIMARY_KEYS = {
    "sensor_readings": ["measured_at", "id"],
}

EXPECTED_NULLABILITY = {
    # 대장은 아홉 칸을 전부 못박는다 — 어느 칸이 "사람이 나중에 채우는 메모"이고 어느
    # 칸이 "물건을 물건이게 하는 값"인지가 이 표에 있다. `mac_address` 는 PK 라 NOT NULL
    # 이 자동이지만 같이 적는다(자연키라 이 칸이 흔들리면 참조 넷이 함께 무너진다).
    ("devices", "mac_address"): False,
    ("devices", "device_type"): False,
    ("devices", "serial_no"): True,
    ("devices", "model"): True,
    ("devices", "firmware_version"): True,
    ("devices", "note"): True,
    # NULL = 보유 중. 폐기가 "값이 있음"이라 NOT NULL 로 못 만든다.
    ("devices", "retired_at"): True,
    ("devices", "created_at"): False,
    ("devices", "updated_at"): False,
    # 상수 생성 컬럼(`'HUB'`). NOT NULL 이 풀리면 복합 FK 가 NULL 행을 통과시켜
    # "한 MAC 이 hubs·nodes 양쪽에 앉는 것"을 막던 장치가 조용히 열린다.
    ("hubs", "device_kind"): False,
    # 존은 여섯 칸을 전부 못박는다. `name`·`status` 가 NULL 이 되면 부분 UNIQUE 의
    # `lower(name)` 과 CHECK 의 `status IN (...)` 이 둘 다 조용히 통과한다(NULL 은
    # 어느 술어도 참으로 만들지 않는다) — 이름 없는 존·어휘 밖 존이 앉는다.
    ("zones", "id"): False,
    ("zones", "store_id"): False,
    ("zones", "name"): False,
    ("zones", "status"): False,
    ("zones", "created_at"): False,
    ("zones", "updated_at"): False,
    # 미배정이 NULL 이다 — NOT NULL 이 되면 존을 안 만든 매장은 에어컨 등록 자체가 막힌다.
    ("aircons", "zone_id"): True,
    # 같은 이유의 피드백 쪽 얼굴이다. 옛 25건에 존이 없고(백필할 재료가 없다), NOT NULL 이
    # 되면 존을 안 만든 매장에서는 피드백 접수 자체가 막힌다.
    ("comfort_feedback", "zone_id"): True,
    # 에어컨에 안 물린 노드의 리딩도 저장한다 — NOT NULL 이 되면 페어링 전·언페어 노드와
    # 존 없는 에어컨의 노드가 보낸 측정값이 저장 단계에서 버려진다.
    ("sensor_readings", "zone_id"): True,
    ("nodes", "name"): True,
    ("store_invitations", "created_by_member_id"): True,
    ("members", "withdrawn_at"): True,
    ("members", "email"): True,
}

ALLOWED_NON_NO_ACTION_FKS = {
    # devices 를 가리키는 FK 넷(`fk_hubs_mac_address_devices` ·
    # `fk_nodes_mac_address_devices` · 복합 둘)은 여기 없다 — 전부 ON DELETE NO ACTION
    # 이라 예외 등록이 필요 없다(20260813_0001 적용 후 information_schema.
    # referential_constraints 로 확인). 배치 줄이 남은 물건은 지워지면 안 되고, 그
    # 판정은 유즈케이스가 409 로 내는 것이지 DB 가 연쇄로 지울 일이 아니다.
    "fk_work_order_devices_hub_id_hubs",
    "fk_work_order_devices_node_id_nodes",
    "fk_work_order_devices_work_order_id",
    # 이력이 매장을 가리키는 FK(20260821_0003). 매장이 이 표의 소유자라, 매장이 사라진
    # 이력은 어느 매장 것인지 말할 수 없는 행이 된다 — 남겨 둘 값이 아니다. 같은 표의
    # 존·회원 FK 는 NO ACTION 이라 여기 없다(존 삭제는 슬롯이 귀속을 먼저 푼다).
    "fk_zone_schedule_changes_store_id_stores",
    # 시간표가 존을 가리키는 FK(20260821_0001). 존이 사라지면 그 시간표는 가리킬 대상이
    # 없어 남겨 둘 값이 아니다 — 형제 표들과 갈리는 자리다. 이력·모드는 "그때 이랬다"를
    # 지는 표라 존 삭제 슬롯이 손으로 정리하지만(귀속 해제 · 행 삭제), 시간표는 존의
    # 현재 설정이라 존과 생명주기가 같다. 그래서 여기만 CASCADE 다.
    "fk_zone_schedules_zone_id_zones",
}

EXPECTED_EXACT_COLUMNS = {
    "comfort_feedback": {
        "id",
        "store_id",
        "member_id",
        # 손님 반응의 공간 귀속(20260814_0002). 매장 축과 **함께** 산다 — `store_id` 를
        # 대체하지 않는다(존이 지워져도 매장 귀속은 남아야 한다).
        "zone_id",
        "feedback_type",
        "created_at",
    },
}

EXPECTED_RUNTIME_EXACT_COLUMNS = {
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
            actual_columns = {
                column["name"] for column in inspector.get_columns(table_name, schema="runtime")
            }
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
            actual_index_names = {
                index["name"] for index in inspector.get_indexes(table_name, schema="runtime")
            }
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

        non_no_action_fks = set(
            connection.execute(
                text(
                    """
                select conname
                from pg_constraint
                where contype = 'f'
                  and connamespace = 'public'::regnamespace
                  and confdeltype != 'a'
                """
                )
            ).scalars()
        )
        assert_empty(
            "foreign keys not using ON DELETE NO ACTION",
            non_no_action_fks - ALLOWED_NON_NO_ACTION_FKS,
        )

    print("db schema smoke test passed")


if __name__ == "__main__":
    main()
