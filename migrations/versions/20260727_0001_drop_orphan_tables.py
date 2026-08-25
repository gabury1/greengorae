"""drop 고아 테이블 3개 (ORM 메타데이터에 없고 앱 코드가 안 쓰는 것)

Revision ID: 20260727_0001
Revises: 20260714_0001
Create Date: 2026-07-27

`alembic check`(target_metadata=Base.metadata, include_schemas=True)가 잡아낸
「DB에는 있는데 ORM에는 없는」 테이블 전부를 제거한다. 실측 기준 세 개이고,
이 셋 말고는 드리프트가 없다.

| 테이블 | 만든 곳 | 앱 코드 참조 | 로컬 행 |
|---|---|---|---|
| device_status_logs | 20260606_0001 | 0건 (scripts/db_schema_smoke.py 목록에만) | 0 |
| weather_readings   | 20260606_0001 | 0건 (docs + 위 스크립트에만) | 0 |
| control_overrides  | 20260703_0001 | 0건 — 저장소·SQL 없음 | 0 |

device_status_logs / weather_readings 는 MVP 스키마에 선언만 해두고 쓰는 코드를
한 번도 붙이지 않았다. 노드 상태는 nodes 테이블의 status/last_seen_at 이,
외기 데이터는 아직 어떤 경로로도 수집하지 않는다.

★ control_overrides — 이전 결정을 뒤집는다
  20260714_0001 헤더는 이 테이블을 「§7 안전목록, 유지 대상」으로 명시했다(은수, 2026-07-14).
  그 뒤 실측에서 **영속화 경로가 애초에 없다**는 것이 확인됐다 — 그때 도메인 모델
  ControlOverride 와 store_schedule_service 가 살아 있었지만 인자로 받아 판정만 했고,
  이 테이블을 읽거나 쓰는 저장소·raw SQL 이 app/ 전체에 0건이었다. 즉 「쓰는데 유지」가
  아니라 「안 쓰는데 남아 있던」 것. 도메인 코드는 건드리지 않는다 — 나중에 영속화를
  붙일 때 스키마는 이 파일의 downgrade 와 20260703_0001 에 그대로 남아 있다.

세 테이블 모두 자식 테이블이 없다(다른 테이블이 이들을 FK로 참조하지 않음) →
drop 순서 무관. control_overrides 만 stores.id 를 참조하는 자식이다.

★ 운영 배포 시 주의
  운영 DB에 행이 있는지 먼저 확인하고, 있으면 `pg_dump -t <table>` 백업 후 적용한다.
  20260703_0001 은 파일 헤더에 [미적용] 표식이 있어 control_overrides 자체가
  운영에 없을 수 있으므로, 세 개 다 IF EXISTS 로 처리해 적용·미적용 양쪽에서 안전하다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20260727_0001"
down_revision: Union[str, None] = "20260714_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # 인덱스는 테이블과 함께 사라지므로 DROP TABLE 만으로 충분하다.
    op.execute("DROP TABLE IF EXISTS control_overrides")
    op.execute("DROP TABLE IF EXISTS device_status_logs")
    op.execute("DROP TABLE IF EXISTS weather_readings")


def downgrade() -> None:
    # 데이터는 복구하지 않는다(스키마만) — drop 시점의 행을 되살릴 방법이 없다.
    # 세 정의 모두 drop 직전 DB 실물(pg_constraint/pg_indexes)에서 뜬 것이라,
    # 20260703_0001 원본이 아니라 20260714_0001 이 'probe' 축을 걷어낸 뒤 상태다.
    op.create_table(
        "weather_readings",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("region", sa.Text(), nullable=False),
        sa.Column("temperature", sa.Numeric(5, 2), nullable=False),
        sa.Column("humidity", sa.Numeric(5, 2), nullable=True),
        sa.Column("extra", postgresql.JSONB(), nullable=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("measured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("measured_at", "id", name="pk_weather_readings"),
        sa.CheckConstraint(
            "humidity is null or humidity between 0 and 100",
            name="ck_weather_readings_humidity",
        ),
    )
    op.create_index(
        "ix_weather_readings_region_measured_at",
        "weather_readings",
        ["region", sa.text("measured_at desc")],
    )

    op.create_table(
        "device_status_logs",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("device_type", sa.Text(), nullable=False),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("battery_level", sa.Integer(), nullable=True),
        sa.Column("rssi", sa.Integer(), nullable=False),
        sa.Column("uptime_seconds", sa.Integer(), nullable=False),
        sa.Column("free_heap", sa.Integer(), nullable=True),
        sa.Column("is_online", sa.Boolean(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("recorded_at", "id", name="pk_device_status_logs"),
        sa.CheckConstraint(
            "device_type in ('HUB', 'SENSOR_NODE', 'IR_NODE')",
            name="ck_device_status_logs_device_type",
        ),
        sa.CheckConstraint(
            "battery_level is null or battery_level between 0 and 100",
            name="ck_device_status_logs_battery_level",
        ),
        sa.CheckConstraint("uptime_seconds >= 0", name="ck_device_status_logs_uptime_seconds"),
        sa.CheckConstraint(
            "free_heap is null or free_heap >= 0", name="ck_device_status_logs_free_heap"
        ),
    )
    op.create_index(
        "ix_device_status_logs_device_recorded_at",
        "device_status_logs",
        ["device_type", "device_id", sa.text("recorded_at desc")],
    )

    op.create_table(
        "control_overrides",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("store_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=True),
        sa.Column("effective_from", sa.DateTime(timezone=True), nullable=False),
        sa.Column("effective_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "status",
            sa.Text(),
            nullable=False,
            server_default=sa.text("'scheduled'"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_control_overrides"),
        sa.ForeignKeyConstraint(
            ["store_id"],
            ["stores.id"],
            name="fk_control_overrides_store_id_stores",
            ondelete="NO ACTION",
        ),
        # 'probe' 는 20260714_0001 에서 걷혔다 — 그 뒤 상태로 복원한다.
        sa.CheckConstraint(
            "kind IN ('off', 'on', 'setpoint')",
            name="ck_control_overrides_kind",
        ),
        sa.CheckConstraint(
            "status IN ('scheduled', 'active', 'done', 'cancelled')",
            name="ck_control_overrides_status",
        ),
    )
    op.create_index(
        "ix_control_overrides_store_id_status",
        "control_overrides",
        ["store_id", "status"],
    )
    # 매장별로 같은 축(끄기/켜기 = A, 설정온도 = B)의 active 오버라이드가 하나만 있게 한다.
    op.execute(
        """
        CREATE UNIQUE INDEX uq_control_overrides_store_axis_active
            ON control_overrides (
                store_id,
                (CASE kind
                    WHEN 'off' THEN 'A'
                    WHEN 'on' THEN 'A'
                    WHEN 'setpoint' THEN 'B'
                    ELSE NULL
                END)
            )
            WHERE status = 'active'
        """
    )
