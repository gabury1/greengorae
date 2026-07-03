"""add store schedule JSONB column and control_overrides table

Revision ID: 20260703_0001
Revises: 20260620_0001
Create Date: 2026-07-03

[미적용] alembic upgrade 절대 실행 금지 — 라이브 DB 연결·변경 위험.
이 파일은 수동 작성이며 리뷰 후 별도 적용 절차를 거친다.

변경 요약:
- stores.schedule  JSONB NOT NULL DEFAULT (operating+temperature 2섹션 구조)
- stores.last_occupied  boolean nullable  (reconcile용 상태 저장)
- control_overrides 테이블 신규  (id, store_id FK, kind CHECK, payload, effective_from/until, status CHECK, created_at)
- ix_control_overrides_store_id_status 인덱스
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260703_0001"
down_revision: Union[str, None] = "20260620_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SCHEDULE_DEFAULT = """{
  "operating": {"hours": [], "special_days": [], "closed_on_holidays": false},
  "temperature": {"default_c": 24.0, "peaks": []}
}"""


def upgrade() -> None:
    # ── stores 컬럼 2개 추가 ─────────────────────────────────────────────
    op.add_column(
        "stores",
        sa.Column(
            "schedule",
            postgresql.JSONB(),
            nullable=False,
            server_default=sa.text(f"'{_SCHEDULE_DEFAULT}'::jsonb"),
        ),
    )
    op.add_column(
        "stores",
        sa.Column("last_occupied", sa.Boolean(), nullable=True),
    )

    # ── control_overrides 테이블 신규 ────────────────────────────────────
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
        sa.CheckConstraint(
            "kind IN ('off', 'on', 'setpoint', 'probe')",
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

    # 축별 active 유니크: store당 각 축(A=off/on, B=setpoint, P=probe)의
    # active 오버라이드는 최대 1개. axis 컬럼 없이 표현식 인덱스로 구현.
    op.execute(
        """
        CREATE UNIQUE INDEX uq_control_overrides_store_axis_active
        ON control_overrides (
            store_id,
            (CASE kind
                WHEN 'off'      THEN 'A'
                WHEN 'on'       THEN 'A'
                WHEN 'setpoint' THEN 'B'
                WHEN 'probe'    THEN 'P'
                ELSE NULL
            END)
        )
        WHERE status = 'active'
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX IF EXISTS uq_control_overrides_store_axis_active")
    op.drop_index(
        "ix_control_overrides_store_id_status",
        table_name="control_overrides",
    )
    op.drop_table("control_overrides")
    op.drop_column("stores", "last_occupied")
    op.drop_column("stores", "schedule")
