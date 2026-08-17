"""create zones + aircons.zone_id — 제어 단위를 에어컨 1대에서 공간으로 옮긴다

Revision ID: 20260814_0001
Revises: 20260813_0001
Create Date: 2026-08-14

**왜.** 지금 제어는 에어컨 1대 = 1단위로 굳어 있어 **한 공간에 에어컨이 두 대인 구조를
표현할 방법이 없다.** SOMA 12F 는 2존이고 두 존 다 에어컨 2대다(은수 실물 확인) — 예외가
아니라 그 매장의 표준 형태다. 이 마이그레이션이 그 공간을 테이블로 세운다.

    zones             공간 — 매장이 부르는 이름으로 산다
    aircons.zone_id   배정 — 컬럼 하나. 미배정은 NULL

**관계 방향이 반대인 이유.** 존이 에어컨 목록을 품지 않고 에어컨이 자기 존을 가리킨다.
한 에어컨은 두 존에 걸치지 않기 때문이다(걸치면 같은 에어컨에 상충 명령이 두 번 나가고
아무도 못 잡는다) — 그래서 관계 테이블이 아니라 nullable FK 컬럼 하나다.
노드는 여기 안 매단다. 노드 24행이 `name` 전부 NULL 이라 사람이 고를 대상이 없고,
노드는 `nodes.aircon_id` 로 에어컨을 따라온다.

**부분 UNIQUE `uq_zones_store_id_name`.** `(store_id, lower(name)) WHERE status='ACTIVE'`.
`lower(name)` 이라 "라운지"/"라운지 " 같은 표기 차이가 아니라 대소문자 차이를 같은 것으로
보고, `ACTIVE` 만 검사해 **접은 존의 이름은 재사용할 수 있다.** 같은 모양의 선례가 이미
넷 있다(`uq_control_policies_active_*` · `uq_store_invitations_open_per_store_role` ·
`uq_nodes_active_aircon_type`).

**첫 데이터 — 빈 테이블을 만들지 않는다.** `aircon_zone_influence` 가 한 번도 안 쓰인 채
`20260714_0001` 로 드롭된 자리라, 이 판은 살아 있는 매장의 실제 배치를 함께 넣는다:

    SOMA 12F  ·  라운지(I1·I2)  ·  컴퓨터존(I3·I4)

NOTE **매장·에어컨 id 를 하드코딩하지 않는다.** `stores.name = 'SOMA 12F'` 로 찾아 넣고,
그 매장이 없는 DB(전용 테스트 DB·새 개발 DB)에서는 **0행**이 되어 조용히 지나간다.
반대로 id 를 박으면 그 DB 들에서 FK 위반으로 터지거나, 더 나쁘게는 엉뚱한 행에 붙는다.
에어컨 매칭은 `name` 접두사다 — `aircons.install_location` 이 SOMA 4대 전부 NULL 이라
공간 정보가 이름 문자열에만 있다(2026-08-14 실측).

**`aircons.updated_at` 은 안 건드린다.** 없던 칸이 생겨 채워진 것이지 그 에어컨이 바뀐
것이 아니다 — 움직이면 "언제 바뀐 에어컨인가"가 흐려진다(`20260804_0001` 이 같은 근거로
같은 선택을 했다). 그래도 이 파일은 `tests/unit/test_clock_injection_convention.py` 의
`_TIMESTAMP_WRITERS["aircons"]` 에 등록돼 있다 — 텍스트 스캐너가 `update aircons` 를
보고 잡기 때문이고, 등록하며 범주를 고르는 행위가 곧 "타임스탬프를 안 쓴다"는 서명이다.

**어휘 리터럴에 대하여.** 아래 CHECK 의 두 값은 도메인 `ZoneStatus` 가 정본이고
`orm/zone.py` 가 그 enum 에서 조립한다. 여기 리터럴로 적힌 것은 마이그레이션이 **그
시점의 스냅샷**이기 때문이다 — 이 레포의 마이그레이션은 앱 코드를 import 하지 않는다
(그러면 나중의 enum 변경이 과거 이력을 조용히 다시 쓴다).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260814_0001"
down_revision: Union[str, None] = "20260813_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_SEED_STORE_NAME = "SOMA 12F"


def uuid_col() -> sa.Uuid:
    return sa.Uuid()


def ts_col() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    # ── ① 공간 테이블 ────────────────────────────────────────────────────────
    op.create_table(
        "zones",
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("store_id", uuid_col(), nullable=False),
        # 매장이 부르는 말 — "라운지" · "컴퓨터존". 길이 상한을 여기서 안 건다 — 그 거절을
        # 말할 어휘가 `ZoneErrorCode` 에 없어(부재·이름 충돌·배정뿐) 상한을 지는 것은 채널
        # DTO 뿐이다(`dashboard_request._ZONE_NAME_MAX_LENGTH` = 100).
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False, server_default=sa.text("'ACTIVE'")),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_zones"),
        sa.ForeignKeyConstraint(
            ["store_id"],
            ["stores.id"],
            name="fk_zones_store_id_stores",
            ondelete="NO ACTION",
        ),
        sa.CheckConstraint("status IN ('ACTIVE', 'INACTIVE')", name="ck_zones_status"),
    )
    # 매장 안에서 이름은 하나 — 표기(대소문자) 차이를 접고, 접힌 존은 안 센다.
    op.create_index(
        "uq_zones_store_id_name",
        "zones",
        ["store_id", sa.text("lower(name)")],
        unique=True,
        postgresql_where=sa.text("status = 'ACTIVE'"),
    )
    # 매장별 존 목록이 첫 조회 경로다. FK 인덱스를 Postgres 가 자동 생성하지 않는다.
    op.create_index("ix_zones_store_id", "zones", ["store_id"])

    # ── ② 배정 컬럼 ─────────────────────────────────────────────────────────
    op.add_column("aircons", sa.Column("zone_id", uuid_col(), nullable=True))
    op.create_foreign_key(
        "fk_aircons_zone_id_zones",
        "aircons",
        "zones",
        ["zone_id"],
        ["id"],
    )
    # 존 → 소속 에어컨 펼치기가 이 인덱스를 탄다(존 1 → 에어컨 N → IR 노드 N).
    op.create_index("ix_aircons_zone", "aircons", ["zone_id"])

    # ── ③ 첫 데이터 — SOMA 12F 두 존 ────────────────────────────────────────
    # 매장이 없으면 CROSS JOIN 이 0행을 내고 아래 UPDATE 도 0행이다(터지지 않는다).
    op.execute(
        f"""
        INSERT INTO zones (id, store_id, name, status, created_at, updated_at)
        SELECT gen_random_uuid(), s.id, z.name, 'ACTIVE', now(), now()
        FROM stores s
        CROSS JOIN (VALUES ('라운지'), ('컴퓨터존')) AS z(name)
        WHERE s.name = '{_SEED_STORE_NAME}'
        """
    )
    # 이름 접두사로 배정한다 — I1·I2 가 한 공간, I3·I4 가 한 공간이다(은수 실물 확인).
    # 존 쪽 매장 술어만으로 매장 경계가 닫힌다: 위 INSERT 가 그 매장에만 존을 만들었고
    # 조인 조건이 `a.store_id = z.store_id` 다.
    #
    # NOTE `LIKE 'I1%'` 가 아니라 `left(name, 2)` 다. 같은 판정이지만 `%` 가 없다 —
    # 드라이버 paramstyle 이 pyformat(psycopg)이라 원문 SQL 의 `%` 는 자리표시자로 읽힐
    # 수 있고, 그때 실패 모드가 "마이그레이션이 못 돈다" 다.
    op.execute(
        """
        UPDATE aircons AS a
        SET zone_id = z.id
        FROM zones AS z
        WHERE z.store_id = a.store_id
          AND (
                (z.name = '라운지'   AND left(a.name, 2) IN ('I1', 'I2'))
             OR (z.name = '컴퓨터존' AND left(a.name, 2) IN ('I3', 'I4'))
          )
        """
    )


def downgrade() -> None:
    # 생성 역순. 배정은 컬럼과 함께 사라지고 에어컨 행 자체는 그대로 남는다 — 다시
    # upgrade 하면 같은 배정이 이름 접두사로 재계산된다(정보 손실 없음).
    op.drop_index("ix_aircons_zone", table_name="aircons")
    op.drop_constraint("fk_aircons_zone_id_zones", "aircons", type_="foreignkey")
    op.drop_column("aircons", "zone_id")
    op.drop_index("ix_zones_store_id", table_name="zones")
    op.drop_index("uq_zones_store_id_name", table_name="zones")
    op.drop_table("zones")
