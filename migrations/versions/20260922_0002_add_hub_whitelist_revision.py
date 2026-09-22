"""hubs 에 화이트리스트 revision 채번 칸을 연다 — 허브별 단조 증가 발급의 저장소.

Revision ID: 20260922_0002
Revises: 20260922_0001
Create Date: 2026-09-22
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "20260922_0002"
down_revision: Union[str, None] = "20260922_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLE = "hubs"
_COLUMN = "whitelist_revision"
_RANGE_CONSTRAINT = "ck_hubs_whitelist_revision_range"
_UINT32_MAX = 4294967295  # mqtt-transport.md 계약 범위 상한


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column(_COLUMN, sa.BigInteger(), nullable=True))
    op.create_check_constraint(
        _RANGE_CONSTRAINT,
        _TABLE,
        f"{_COLUMN} IS NULL OR {_COLUMN} BETWEEN 1 AND {_UINT32_MAX}",
    )


def downgrade() -> None:
    op.drop_constraint(_RANGE_CONSTRAINT, _TABLE, type_="check")
    op.drop_column(_TABLE, _COLUMN)
