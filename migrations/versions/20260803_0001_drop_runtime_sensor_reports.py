"""runtime.sensor_reports 를 걷는다 — 읽는 소비자가 없다

이 테이블은 허브가 올린 수신 원본을 통째로 쌓았다. 걷는 근거는 **소비자 부재**이고, 세 층으로
교차 실측했다(2026-08-03):

  · 컨테이너 stdout 7일 — `GET /` 63,738건 중 `/devices/reports` **0건**.
    (대조군이 있어 부재가 증거가 된다 — 같은 로그에 다른 GET 이 6만 건 넘게 잡힌다.)
  · `greengorae-dashboard` 레포 — API 경로 52개가 잡히는 검색에서 참조 **없음**.
  · 앱 안 — `ReportService.get_history` → `TelemetryRepository.get_reports` 위로 다른 소비자 없음.

프로덕션 실측(2026-08-03): 257,477행 / 65MB / 2026-07-07 ~ 08-03.

⚠️ **`downgrade` 는 테이블을 되만들 뿐 데이터는 못 되살린다.** 위 27일치 배터리·`free_heap`·
`uptime_ms`·`lux`·WiFi RSSI 이력은 이 마이그레이션이 프로덕션에 적용되는 순간 영영 사라진다.
은수 판단으로 덤프를 뜨지 않았다("그거 다 쓰레기값이야", 2026-08-03).

**같은 판에서 함께 옮긴 것**: 그 다섯 필드는 이제 구조화 로그(로키) 페이로드에 실린다
(`ReportService.process_report`). 다만 로키 보존이 30일이라 무기한 보관은 아니다 — 백로그 H.

**이 자리는 다시 세워질 예정이다**(백로그 I). 노드·허브 상태 추적 원장이 필요한데, 지금 모양은
`hub_id`/`node_id` 가 MAC 문자열이고 FK 도 엔티티도 없어 되살릴 값이 없었다. 되살릴 때는
`nodes.last_seen_at`·`hubs.last_seen_at` 과 겹치는지부터 재라 — 새 테이블이 아니라 그 컬럼을
넓히는 판일 수 있다.

Revision ID: 20260803_0001
Revises: 20260728_0003
Create Date: 2026-08-03
"""

import sqlalchemy as sa
from alembic import op

revision = "20260803_0001"
down_revision = "20260728_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_table("sensor_reports", schema="runtime")


def downgrade() -> None:
    """테이블 모양만 되돌린다 — **행은 안 돌아온다**(모듈 docstring).

    컬럼·인덱스·제약은 `20260606_0002_runtime_repository_tables.py` 가 만든 것과 같게 둔다.
    이름을 손으로 적는 이유는 그때와 같다: `naming_convention` 의 `pk_%(table_name)s` 는
    스키마를 모르는데 DB 는 `pk_runtime_<table>` 로 이미 명명돼 있다.
    """
    op.create_table(
        "sensor_reports",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("hub_id", sa.Text(), nullable=False),
        sa.Column("node_id", sa.Text(), nullable=False),
        sa.Column("node_type", sa.Text(), nullable=False),
        sa.Column("temperature", sa.Numeric(5, 2), nullable=True),
        sa.Column("humidity", sa.Numeric(5, 2), nullable=True),
        sa.Column("lux", sa.Numeric(10, 2), nullable=True),
        sa.Column("battery_voltage", sa.Numeric(10, 3), nullable=True),
        sa.Column("ble_rssi", sa.Integer(), nullable=True),
        sa.Column("wifi_rssi", sa.Integer(), nullable=True),
        sa.Column("free_heap", sa.Integer(), nullable=True),
        sa.Column("uptime_ms", sa.BigInteger(), nullable=True),
        sa.Column("timestamp", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.CheckConstraint(
            "humidity is null or humidity between 0 and 100",
            name="ck_runtime_sensor_reports_humidity",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_runtime_sensor_reports"),
        schema="runtime",
    )
    op.create_index(
        "ix_runtime_sensor_reports_node_id",
        "sensor_reports",
        ["node_id", "id"],
        schema="runtime",
    )
    op.create_index(
        "ix_runtime_sensor_reports_hub_id",
        "sensor_reports",
        ["hub_id"],
        schema="runtime",
    )
