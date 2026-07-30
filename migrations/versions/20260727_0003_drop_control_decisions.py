"""drop control_decisions + device_commands.decision_id (자동제어 철거의 잔해)

Revision ID: 20260727_0003
Revises: 20260727_0002
Create Date: 2026-07-27

이 테이블은 자동제어(qp/rule)가 제어 틱마다 남기던 판단 이력이다. 그 자동제어가
`57729c4`(TG-222)에서 철거되면서 **쓰는 주체가 사라졌고, 읽는 쿼리 5개만 남았다.**

실측:
- 프로덕션 INSERT 0곳 (dev_seed 에만 있었다)
- SELECT 5곳 — insights(절감) · store(스냅샷) · feedback · device_command · device
- 전부 outerjoin/집계라 **터지지 않고 조용히 빈 값**을 만들었다

그 결과가 절감 산정이다. 2026-06-10 실캡처 응답이 이미 `insufficient_data` 였다
(greengorae-dashboard/src/lib/api/__fixtures__/savings-estimate.json).

★ 응답 계약
  - `GET /dashboard/stores/{id}/savings-estimate` 는 **엔드포인트째 철거**했다.
    FE 에 호출 코드가 0건이었다(fixture 파일만 존재).
  - `GET /mobile/home` 의 `savings_estimate` 조각은 **유지**한다 — 앱이 읽는다.
    근거가 없어도 `SavingsEstimateService` 가 `insufficient_data` 를 그대로 내므로
    응답 형태가 바뀌지 않는다. 산식도 남겨뒀다(근거를 다시 붙이면 그대로 살아난다).

★ device_commands.decision_id 를 함께 건다
  FK 가 이 테이블을 가리키므로 컬럼을 남기면 테이블을 못 지운다. 이 컬럼은
  `source='AUTO'` 명령만 채웠는데, AUTO 를 만드는 코드도 이미 없다(dev_seed 뿐이었다).
  API 응답에 나가지 않았고(wire 스냅샷 0건), 유일한 read model 필드도 읽는 곳이 0건이었다.
  같은 이유로 `ck_device_commands_auto_source` CHECK 도 함께 걷는다.

★ 운영 배포 시 주의
  운영에 판단 이력이 남아 있을 수 있다(자동제어가 돌던 기간). 절감 재설계 때
  참고할 값이면 `pg_dump -t control_decisions` 로 먼저 뜬다 —
  특히 `reasoning->>'avoided_runtime_min'` 이 절감 산식의 유일한 입력이었다.
  삭제 순서는 자식(device_commands.decision_id) → 부모(control_decisions).
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql


revision: str = "20260727_0003"
down_revision: Union[str, None] = "20260727_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # ① 자식 쪽 참조부터 끊는다 — CHECK → 인덱스 → 컬럼(FK 는 컬럼과 함께 사라진다).
    op.execute("ALTER TABLE device_commands DROP CONSTRAINT IF EXISTS ck_device_commands_auto_source")
    op.execute("DROP INDEX IF EXISTS ix_device_commands_decision_id")
    op.execute("ALTER TABLE device_commands DROP COLUMN IF EXISTS decision_id")
    # ② 부모 테이블.
    op.execute("DROP TABLE IF EXISTS control_decisions")


def downgrade() -> None:
    # 데이터는 복구하지 않는다(스키마만). 정의는 drop 직전 DB 실물 기준 —
    # 'probe' 축이 걷힌 뒤 상태(20260714_0001)를 반영한다.
    op.create_table(
        "control_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("store_id", sa.Uuid(), nullable=False),
        sa.Column("aircon_id", sa.Uuid(), nullable=False),
        sa.Column("policy_id", sa.Uuid(), nullable=False),
        sa.Column("cycle_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("input_indoor_temp", sa.Numeric(5, 2), nullable=False),
        sa.Column("input_outdoor_temp", sa.Numeric(5, 2), nullable=True),
        sa.Column("input_humidity", sa.Numeric(5, 2), nullable=True),
        sa.Column("target_temp", sa.Numeric(5, 2), nullable=False),
        sa.Column("decided_action", sa.Text(), nullable=False),
        sa.Column("decided_temp", sa.Numeric(5, 2), nullable=True),
        sa.Column("reasoning", postgresql.JSONB(), nullable=False),
        sa.Column("command_issued", sa.Boolean(), nullable=False, server_default=sa.text("false")),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("now()"),
        ),
        sa.PrimaryKeyConstraint("id", name="pk_control_decisions"),
        sa.ForeignKeyConstraint(
            ["store_id"], ["stores.id"], name="fk_control_decisions_store_id_stores", ondelete="NO ACTION"
        ),
        sa.ForeignKeyConstraint(
            ["aircon_id"],
            ["aircons.id"],
            name="fk_control_decisions_aircon_id_aircons",
            ondelete="NO ACTION",
        ),
        sa.ForeignKeyConstraint(
            ["policy_id"],
            ["control_policies.id"],
            name="fk_control_decisions_policy_id_control_policies",
            ondelete="NO ACTION",
        ),
        sa.CheckConstraint(
            "input_humidity is null or input_humidity between 0 and 100",
            name="ck_control_decisions_input_humidity",
        ),
        sa.CheckConstraint(
            "decided_action IN ('MAINTAIN', 'COOL_ON', 'COOL_OFF', 'FAN_ONLY', 'HEAT_ON', 'ADJUST_TEMP')",
            name="ck_control_decisions_action",
        ),
        sa.CheckConstraint(
            "decided_action != 'ADJUST_TEMP' or decided_temp is not null",
            name="ck_control_decisions_decided_temp",
        ),
    )
    op.create_index(
        "ix_control_decisions_aircon_cycle_at",
        "control_decisions",
        ["aircon_id", sa.text("cycle_at desc")],
    )

    op.add_column("device_commands", sa.Column("decision_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_device_commands_decision_id_control_decisions",
        "device_commands",
        "control_decisions",
        ["decision_id"],
        ["id"],
        ondelete="NO ACTION",
    )
    op.create_index("ix_device_commands_decision_id", "device_commands", ["decision_id"])
    op.create_check_constraint(
        "ck_device_commands_auto_source",
        "device_commands",
        "source != 'AUTO' or decision_id is not null",
    )
