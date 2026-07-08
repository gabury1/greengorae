"""add nodes.setpoint_offset (per-zone setpoint offset)

Revision ID: 20260705_0002
Revises: 20260705_0001
Create Date: 2026-07-05

[미적용] alembic upgrade 절대 실행 금지 — 라이브 DB 연결·변경 위험.
이 파일은 수동 작성이며 리뷰 후 별도 적용 절차(배포 게이트)를 거친다.

변경 요약 (TG-159):
- nodes 에 setpoint_offset(℃) 컬럼 신규. 존(SENSOR_NODE)별 목표온도 오프셋으로,
  제어 setpoint = base(store resolve) + node.setpoint_offset 로 (N,) 벡터화된다.
- server_default 0 · NOT NULL → 기존 행은 0 으로 채워져 무회귀(base 그대로).
  build_control_input 이 오프셋 전부 0 이면 스칼라 fast-path(bit-identical) 유지.
- IR_NODE 등 비센서 노드도 컬럼은 갖지만 제어는 SENSOR_NODE 만 읽으므로 무영향.
- 별도 백필 불필요(server_default 가 기존 행 채움).
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260705_0002"
down_revision: Union[str, None] = "20260705_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "nodes",
        sa.Column(
            "setpoint_offset",
            postgresql.DOUBLE_PRECISION(),
            nullable=False,
            server_default=sa.text("0"),
        ),
    )


def downgrade() -> None:
    op.drop_column("nodes", "setpoint_offset")
