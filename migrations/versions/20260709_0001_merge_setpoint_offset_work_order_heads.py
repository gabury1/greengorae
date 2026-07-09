"""merge setpoint_offset + work_order/invitation heads

Revision ID: 20260709_0001
Revises: 20260705_0002, 20260708_0001
Create Date: 2026-07-09 02:55:22.658839

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa



revision: str = '20260709_0001'
down_revision: Union[str, None] = ('20260705_0002', '20260708_0001')
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
