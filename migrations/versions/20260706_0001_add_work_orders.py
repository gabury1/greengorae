"""create work_orders / work_order_devices (설치 작업서)

Revision ID: 20260706_0001
Revises: 20260705_0001
Create Date: 2026-07-06

[미적용] alembic upgrade 절대 실행 금지 — 라이브 DB 연결·변경 위험.
이 파일은 수동 작성이며 리뷰 후 별도 적용 절차를 거친다.

변경 요약 (TG-192):
- work_orders: 설치 작업서 — 누가(installer 자유텍스트)/언제(scheduled_date)/
  어느 매장(store_id)/상태(SCHEDULED|COMPLETED|CANCELED). 완료는 수동 버튼이며,
  완료 시 매장 ONBOARDING→ACTIVE 전환은 앱 레이어가 단일 트랜잭션으로 수행.
- work_order_devices: 작업서↔장치(허브 XOR 노드) 조인 + 배정 시점 스냅샷.
  FK는 SET NULL — 장치가 삭제·재배정돼도 mac_address/name 스냅샷으로
  "설치 당시 대상" 이력이 유지된다 (codex 검토 반영, 스펙 참조).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260706_0001"
down_revision: Union[str, None] = "20260705_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def uuid_col() -> sa.Uuid:
    return sa.Uuid()


def ts_col() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def fk(column: str, target: str, name: str, ondelete: str = "NO ACTION") -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [target], name=name, ondelete=ondelete)


def upgrade() -> None:
    op.create_table(
        "work_orders",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("installer_name", sa.Text(), nullable=False),
        sa.Column("installer_phone", sa.Text(), nullable=True),
        sa.Column("scheduled_date", sa.Date(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'SCHEDULED'")),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("completed_at", ts_col(), nullable=True),
        sa.Column("canceled_at", ts_col(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_work_orders"),
        fk("store_id", "stores.id", "fk_work_orders_store_id_stores"),
        sa.CheckConstraint(
            "status IN ('SCHEDULED', 'COMPLETED', 'CANCELED')",
            name="ck_work_orders_status",
        ),
        # DTO 검증 우회 경로(내부 호출·미래 endpoint) 대비 심층방어
        sa.CheckConstraint(
            "btrim(installer_name) <> '' AND char_length(installer_name) <= 100",
            name="ck_work_orders_installer_name",
        ),
        sa.CheckConstraint(
            "installer_phone IS NULL OR char_length(installer_phone) <= 32",
            name="ck_work_orders_installer_phone_len",
        ),
        sa.CheckConstraint(
            "note IS NULL OR char_length(note) <= 500",
            name="ck_work_orders_note_len",
        ),
    )
    op.create_index("ix_work_orders_store_id", "work_orders", ["store_id"])
    op.create_index("ix_work_orders_status_scheduled_date", "work_orders", ["status", "scheduled_date"])

    op.create_table(
        "work_order_devices",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("work_order_id", uuid_col(), nullable=False),
        sa.Column("device_kind", sa.Text(), nullable=False),
        sa.Column("hub_id", uuid_col(), nullable=True),
        sa.Column("node_id", uuid_col(), nullable=True),
        # 배정 시점 스냅샷 — 장치 row가 사라져도 작업서 이력은 남는다
        sa.Column("mac_address", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_work_order_devices"),
        fk("work_order_id", "work_orders.id", "fk_work_order_devices_work_order_id", ondelete="CASCADE"),
        fk("hub_id", "hubs.id", "fk_work_order_devices_hub_id_hubs", ondelete="SET NULL"),
        fk("node_id", "nodes.id", "fk_work_order_devices_node_id_nodes", ondelete="SET NULL"),
        sa.CheckConstraint(
            "device_kind IN ('HUB', 'NODE')",
            name="ck_work_order_devices_kind",
        ),
        sa.CheckConstraint(
            "(device_kind = 'HUB' AND node_id IS NULL) OR (device_kind = 'NODE' AND hub_id IS NULL)",
            name="ck_work_order_devices_kind_ref",
        ),
    )
    op.create_index("ix_work_order_devices_work_order_id", "work_order_devices", ["work_order_id"])
    # 같은 작업서에 같은 장치 중복 금지 — SET NULL 이후 NULL은 중복 허용 (부분 unique)
    op.create_index(
        "uq_work_order_devices_hub",
        "work_order_devices",
        ["work_order_id", "hub_id"],
        unique=True,
        postgresql_where=sa.text("hub_id IS NOT NULL"),
    )
    op.create_index(
        "uq_work_order_devices_node",
        "work_order_devices",
        ["work_order_id", "node_id"],
        unique=True,
        postgresql_where=sa.text("node_id IS NOT NULL"),
    )
    # FK 컬럼 인덱스 — Postgres는 FK 인덱스를 자동 생성하지 않음 (삭제/조인 경로)
    op.create_index(
        "ix_work_order_devices_hub_id",
        "work_order_devices",
        ["hub_id"],
        postgresql_where=sa.text("hub_id IS NOT NULL"),
    )
    op.create_index(
        "ix_work_order_devices_node_id",
        "work_order_devices",
        ["node_id"],
        postgresql_where=sa.text("node_id IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("ix_work_order_devices_node_id", table_name="work_order_devices")
    op.drop_index("ix_work_order_devices_hub_id", table_name="work_order_devices")
    op.drop_index("uq_work_order_devices_node", table_name="work_order_devices")
    op.drop_index("uq_work_order_devices_hub", table_name="work_order_devices")
    op.drop_index("ix_work_order_devices_work_order_id", table_name="work_order_devices")
    op.drop_table("work_order_devices")
    op.drop_index("ix_work_orders_status_scheduled_date", table_name="work_orders")
    op.drop_index("ix_work_orders_store_id", table_name="work_orders")
    op.drop_table("work_orders")
