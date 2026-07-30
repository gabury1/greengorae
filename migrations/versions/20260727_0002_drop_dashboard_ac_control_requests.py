"""drop dashboard_ac_control_requests (쓰기 전용 — 읽는 코드 0건)

Revision ID: 20260727_0002
Revises: 20260727_0001
Create Date: 2026-07-27

실측 근거:
- INSERT 1곳  postgres_device_command_repository.create_dashboard_manual_control_records
- SELECT 0곳  이 테이블을 조회하는 엔드포인트·저장소 메서드가 없다
- DELETE 1곳  에어컨 삭제 캐스케이드(그 자체가 이 테이블 때문에 생긴 일)
- 자식 FK 0개 (아무도 이 테이블을 참조하지 않는다)

즉 넣기만 하고 아무도 안 읽는 테이블이다. 감사 목적이라면 남길 근거가 되지만,
읽는 경로가 처음부터 없었으므로 「감사 로그」로도 쓰인 적이 없다. 은수 결정(2026-07-27).

★ 응답 계약은 유지한다
  수동 제어 응답의 `control_request_id`(dashboard_manual_control wire 스냅샷)는 그대로
  발급해 반환한다. 저장만 멈춘다 — 이 id로 조회할 수 있는 엔드포인트가 애초에 0개라
  FE 관점에서 관측 가능한 차이가 없다. 필드 자체를 응답에서 빼는 것은 FE 동시 수정이
  필요한 별건이다.

★ 운영 배포 시 주의
  운영에 행이 쌓여 있을 수 있다(수동 제어를 쓴 만큼). 이력을 보존할 생각이면
  `pg_dump -t dashboard_ac_control_requests` 로 먼저 뜬다. 그 뒤에는 어디서도
  참조하지 않으므로 drop 자체는 다른 테이블에 영향이 없다.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20260727_0002"
down_revision: Union[str, None] = "20260727_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("DROP TABLE IF EXISTS dashboard_ac_control_requests")


def downgrade() -> None:
    # 데이터는 복구하지 않는다(스키마만). 정의는 drop 직전 DB 실물 기준.
    op.create_table(
        "dashboard_ac_control_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("store_id", sa.Uuid(), nullable=False),
        sa.Column("aircon_id", sa.Uuid(), nullable=False),
        sa.Column("member_id", sa.Uuid(), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_dashboard_ac_control_requests"),
        sa.ForeignKeyConstraint(
            ["store_id"],
            ["stores.id"],
            name="fk_dashboard_ac_control_requests_store_id_stores",
            ondelete="NO ACTION",
        ),
        sa.ForeignKeyConstraint(
            ["aircon_id"],
            ["aircons.id"],
            name="fk_dashboard_ac_control_requests_aircon_id_aircons",
            ondelete="NO ACTION",
        ),
        sa.ForeignKeyConstraint(
            ["member_id"],
            ["members.id"],
            name="fk_dashboard_ac_control_requests_member_id_members",
            ondelete="NO ACTION",
        ),
    )
    op.create_index(
        "ix_dashboard_ac_control_requests_store_created_at",
        "dashboard_ac_control_requests",
        ["store_id", sa.text("created_at desc")],
    )
