"""create aircon_zone_influence table (structural seed prior for W)

Revision ID: 20260705_0001
Revises: 20260703_0001
Create Date: 2026-07-05

[미적용] alembic upgrade 절대 실행 금지 — 라이브 DB 연결·변경 위험.
이 파일은 수동 작성이며 리뷰 후 별도 적용 절차를 거친다.

변경 요약 (TG-158):
- 열모델 W(prediction_gain)의 **구조 seed prior**를 담는 관계형 테이블 신규.
  기존 cold-start seed는 build_initial_state의 seed_gain*eye(대각 단위행렬×0.5)였고,
  off-diagonal(cross-zone 커플링)을 표현할 방법이 없었다.
- aircon_zone_influence: 제어축(aircon) × zone축(SENSOR_NODE)별 커플링 계수 w_ij.
  zone은 별도 테이블 없이 SENSOR_NODE(nodes.node_type='SENSOR_NODE')를 재사용한다.
- 백필: 활성 SENSOR_NODE마다 자기 aircon과의 **대각 행 1개**(w_ij=0.5=config.seed_gain)만
  INSERT. off-diagonal은 미삽입 → materialize 시 0 → seed_gain*eye 정확 재현 → 무회귀.
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql


revision: str = "20260705_0001"
down_revision: Union[str, None] = "20260703_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def uuid_col() -> sa.Uuid:
    return sa.Uuid()


def ts_col() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def fk(column: str, target: str, name: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint([column], [target], name=name, ondelete="NO ACTION")


def upgrade() -> None:
    op.create_table(
        "aircon_zone_influence",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        # 제어축: 어느 에어컨이 미는지
        sa.Column("aircon_id", uuid_col(), nullable=False),
        # zone축: 어느 zone(=SENSOR_NODE)에 영향이 실리는지
        sa.Column("sensor_node_id", uuid_col(), nullable=False),
        # 커플링 계수 (℃/u). 대각=자기 zone, off-diagonal=cross-zone.
        sa.Column("w_ij", postgresql.DOUBLE_PRECISION(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_aircon_zone_influence"),
        fk("store_id", "stores.id", "fk_aircon_zone_influence_store_id_stores"),
        fk("aircon_id", "aircons.id", "fk_aircon_zone_influence_aircon_id_aircons"),
        fk("sensor_node_id", "nodes.id", "fk_aircon_zone_influence_sensor_node_id_nodes"),
    )
    # 활성 (aircon, sensor_node) 쌍은 최대 1개 — partial unique index (control_policies 패턴).
    op.create_index(
        "uq_aircon_zone_influence_active_pair",
        "aircon_zone_influence",
        ["aircon_id", "sensor_node_id"],
        unique=True,
        postgresql_where=sa.text("is_active"),
    )
    op.create_index(
        "ix_aircon_zone_influence_store_active",
        "aircon_zone_influence",
        ["store_id"],
        postgresql_where=sa.text("is_active"),
    )

    # ── 백필 ────────────────────────────────────────────────────────────────
    # 활성 SENSOR_NODE(aircon 연결됨, status ONLINE/PROVISIONING)마다 그 aircon과의
    # 대각 행 1개만 INSERT. w_ij=0.5 = ControlMappingConfig.seed_gain(container.py:194).
    # off-diagonal은 넣지 않으므로 materialize 시 gain=seed_gain*eye 그대로 재현(무회귀).
    op.execute(
        """
        INSERT INTO aircon_zone_influence
            (id, store_id, aircon_id, sensor_node_id, w_ij, is_active, created_at, updated_at)
        SELECT
            gen_random_uuid(),
            a.store_id,
            a.id,
            n.id,
            0.5,          -- = ControlMappingConfig.seed_gain (cold-start 대각 seed)
            true,
            now(),
            now()
        FROM nodes n
        JOIN aircons a ON a.id = n.aircon_id
        WHERE n.node_type = 'SENSOR_NODE'
          AND n.aircon_id IS NOT NULL
          AND n.status IN ('ONLINE', 'PROVISIONING')
        """
    )


def downgrade() -> None:
    op.drop_index(
        "ix_aircon_zone_influence_store_active",
        table_name="aircon_zone_influence",
    )
    op.drop_index(
        "uq_aircon_zone_influence_active_pair",
        table_name="aircon_zone_influence",
    )
    op.drop_table("aircon_zone_influence")
