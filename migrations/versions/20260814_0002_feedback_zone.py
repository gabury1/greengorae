"""add comfort_feedback.zone_id — 손님 반응을 매장이 아니라 공간에 매단다

Revision ID: 20260814_0002
Revises: 20260814_0001
Create Date: 2026-08-14

**왜.** 피드백은 지금 매장 단위로만 쌓인다 — "이 매장 누군가 덥다고 했다" 까지다. 제어
단위가 공간(`zones`, 20260814_0001)으로 옮겨 가는 판에서 그 입력도 같은 단위여야 한다:
*"이 존에 최근 뭐가 왔나"* 가 자동 제어의 물음이 되기 때문이다. 이 마이그레이션은 그
귀속 컬럼 하나와, 그 물음이 탈 인덱스 하나를 놓는다.

    comfort_feedback.zone_id            귀속 — 컬럼 하나. 못 정하면 NULL
    ix_comfort_feedback_zone_created    (zone_id, created_at DESC)

**NOT NULL 로 안 만든다.** 두 방향으로 막히기 때문이다. 이미 쌓인 25건에는 존이 없어
백필할 값 자체가 없고(존이 오늘 생겼다), 앞으로도 존을 아직 안 만든 매장에서는 피드백
자체가 안 들어가게 된다 — 귀속을 못 정한다고 손님 반응을 버리는 것은 이 컬럼이 하려던
일의 반대다. 앱이 `zone_id` 를 보내기 전까지 값이 NULL 인 것이 **정상 상태**다.

**`store_id` 를 안 걷는다.** 존이 지워져도 매장 귀속은 남아야 한다 — 오늘 원장을 읽는
두 경로(자동제어 중지 창 판정 · 최근 이벤트 피드)가 전부 매장 축이고, 존은 그 위에 더
얹히는 축이지 대체가 아니다.

**인덱스 정렬이 `created_at DESC` 다.** 형제 `ix_comfort_feedback_store_created_at` 과 같은
모양이고 같은 이유다 — 원장을 읽는 질의는 "최근 것부터"라, 정렬 방향이 인덱스와 같아야
별도 정렬 없이 앞머리만 읽고 끝난다. **다만 존 축으로 읽는 질의는 아직 없다** — 오늘
`zone_id` 에 닿는 SQL 은 존 삭제 시 귀속을 푸는 UPDATE 하나뿐이라, 이 인덱스는 그 질의가
설 때를 위해 방향까지 미리 맞춰 둔 것이다.

NOTE **`created_at` 을 안 건드린다.** 없던 칸이 생긴 것이지 그 피드백이 바뀐 것이 아니다
(`20260814_0001` 이 `aircons.zone_id` 를 채우면서 같은 선택을 했다 — 그 파일이 그렇게 적어
뒀다).
이 컬럼은 DB 시계를 유지해야 하는 자리이기도 하다 — 자동제어 중지 창이 `>= now() -
make_interval(…)` 로 DB 시계와 직접 비교하고, `device_commands` 와의 union_all 커서가
같은 값으로 잘린다(clock 규약 §4 (a)(b)).

**백필이 없다.** `20260814_0001` 이 이름 접두사로 에어컨을 존에 배정한 것과 달리, 여기는
옛 행을 어느 존에 넣을지 말해 주는 재료가 아무 데도 없다 — 피드백 행에 남은 것은
매장·회원·종류·시각뿐이고, 그중 무엇도 공간을 가리키지 않는다. 추측으로 채우면 그 값이
나중에 "손님이 실제로 고른 존" 과 구별되지 않는다.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260814_0002"
down_revision: Union[str, None] = "20260814_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("comfort_feedback", sa.Column("zone_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        "fk_comfort_feedback_zone_id_zones",
        "comfort_feedback",
        "zones",
        ["zone_id"],
        ["id"],
    )
    # "이 존에 최근 뭐가 왔나" 가 제어의 입력이다 — 존으로 좁히고 최근 것부터 읽는다.
    op.create_index(
        "ix_comfort_feedback_zone_created",
        "comfort_feedback",
        ["zone_id", sa.text("created_at desc")],
    )


def downgrade() -> None:
    # 생성 역순. 귀속은 컬럼과 함께 사라지고 피드백 행 자체는 그대로 남는다 — 다시
    # upgrade 해도 옛 행은 NULL 이다(위 "백필이 없다").
    op.drop_index("ix_comfort_feedback_zone_created", table_name="comfort_feedback")
    op.drop_constraint("fk_comfort_feedback_zone_id_zones", "comfort_feedback", type_="foreignkey")
    op.drop_column("comfort_feedback", "zone_id")
