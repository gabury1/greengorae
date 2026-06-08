"""add fan and heat control actions

Revision ID: 20260607_0004
Revises: 20260606_0003
Create Date: 2026-06-07

"""
from typing import Sequence, Union

from alembic import op


revision: str = "20260607_0004"
down_revision: Union[str, None] = "20260606_0003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


NEW_ACTIONS = "('MAINTAIN', 'COOL_ON', 'COOL_OFF', 'FAN_ONLY', 'HEAT_ON', 'ADJUST_TEMP')"
OLD_ACTIONS = "('MAINTAIN', 'COOL_ON', 'COOL_OFF', 'ADJUST_TEMP')"


def upgrade() -> None:
    op.drop_constraint("ck_control_decisions_action", "control_decisions", type_="check")
    op.create_check_constraint(
        "ck_control_decisions_action",
        "control_decisions",
        f"decided_action in {NEW_ACTIONS}",
    )


def downgrade() -> None:
    op.drop_constraint("ck_control_decisions_action", "control_decisions", type_="check")
    op.create_check_constraint(
        "ck_control_decisions_action",
        "control_decisions",
        f"decided_action in {OLD_ACTIONS}",
    )
