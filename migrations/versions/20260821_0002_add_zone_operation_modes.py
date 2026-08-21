"""create zone_operation_modes — 사장님이 고른 자동/수동을 존마다 담고 복귀를 예약한다

Revision ID: 20260821_0002
Revises: 20260821_0001
Create Date: 2026-08-21

**왜.** 시간표(`20260821_0001`)가 섰지만 *"오늘은 내가 직접 잡을게"* 를 적을 칸이 없다.
그 의사표시를 담을 곳이 없으면 자동제어가 돌아왔을 때 사장님이 리모컨으로 튼 것을 서버가
되돌리고, 그 경로가 실제로 사고를 냈다. 이 마이그레이션이 그 칸을 존 축으로 세운다.

    zone_operation_modes   지시 — (존, 모드, 언제부터) 하나가 그때부터의 운영 방식이다

**만료가 컬럼이 아니라 행이다.** *"8시간 뒤 자동"* 은 `until` 칸을 채우는 것이 아니라
지금 `MANUAL` 행과 8시간 뒤 `AUTO` 행을 함께 넣는 것이다. 그래서 만료 시각에 무엇을
발동시킬 필요가 없다 — 그 시각이 지난 뒤 판정이 읽으면 답이 이미 `AUTO` 다. `until` 을
컬럼으로 두면 틱마다 `until > now` 를 재고 만료 순간 재발행을 트리거하는 상태 기계가 하나
더 생긴다. 시간표와 같은 전환점 모델이라 이 판에서 개념이 하나로 줄어든다.

**축이 둘이라 시각 칸이 둘이다.** `effective_at` 은 *언제부터 효력인가*(판정이 읽는다),
`created_at` 은 *언제 지시했나*(감사가 읽는다). `created_at` 은 늘 과거라 그 칸 하나로는
미래 예약을 담을 수 없다 — 둘을 합치면 *"언제 예약했는데 언제부터 도나"* 를 사람에게 답할
수 없게 된다.

**취소는 소프트다**(`cancelled_at`). 새 예약이 들어오면 살아 있는 미래 행을 먼저 접어야
지난 예약의 `AUTO` 가 나중에 발동하지 않는데, 그것을 DELETE 로 하면 *"예약했는데 왜 아직
수동이야"* 에 답할 실체가 사라진다. 이 레포는 예정된 것의 취소를 전부 소프트로 한다
(`work_orders.canceled_at` · `control_policies.status`).

**조회 인덱스 하나.** 판정 질의가 `WHERE zone_id = ? AND effective_at <= now() AND
cancelled_at IS NULL ORDER BY effective_at DESC LIMIT 1` 이라 `(zone_id, effective_at
DESC)` 앞머리로 닫힌다. 방향을 `DESC` 로 박는 것이 요점이고, `cancelled_at` 은 넣지
않는다 — 걸러 낼 행이 거의 없는 술어이고 부분 인덱스로 만들면 취소된 행을 읽는 질의가
못 탄다. `zone_schedules` 와 갈리는 자리다(그쪽은 PK 앞머리로 닫혀 인덱스가 없다).

NOTE **백필이 없는 것이 정상이다.** 옮겨 담을 원천이 없다 — 지금 어디에도 *"이 존은
수동"* 이라는 사실이 저장돼 있지 않다. 그리고 **행이 0개인 존의 답은 `AUTO`** 다:
`zone_mode_service.resolve_mode` 가 *"앞선 살아 있는 지시가 없으면 AUTO"* 로 판정하므로
빈 표가 곧 *"전 존 자동 운영"* 이고, 기본 행을 심으면 사람이 누르지도 않은 지시가
이력에 남는다. `20260821_0001` 이 백필을 든 것은 그쪽에 옮길 원천(`stores.schedule`)이
실제로 있었기 때문이다.

NOTE **FK 가 `NO ACTION` 이라 이 표가 존 삭제를 막는다.** DB 에 정리를 맡기지 않는다는
뜻이고, 그래서 `zone_schedules` 의 CASCADE 와 갈린다. 참조가 남은 채 존 DELETE 가 나가면
IntegrityError 로 번역 없는 500 이 된다 — **`postgres_zone_repository.delete` 가 이 표를
먼저 정리하는 문장을 내야 하고, 그것은 이 판의 F1 항목이 진다.** 무엇으로 정리하는지
(귀속 해제냐 행 삭제냐)는 스키마가 아니라 그 슬롯의 판단이라 근거도 거기 산다. 그 슬롯
docstring 이 이미 적어 뒀다: *"존을 참조하는 FK 가 또 늘면 그때 이 슬롯이 함께 안 바뀌는
것이 실패 지점이다."* 이 마이그레이션이 그 "또 늘었다" 에 해당한다. 재는 명령은 `\\d zones` 의 'Referenced by'
절이고, 지켜야 하는 것은 그 출력과 슬롯이 발행하는 문장 목록이 짝을 이루느냐다.

**어휘 리터럴에 대하여.** 아래 CHECK 의 두 값은 도메인 `OperationMode` 가 정본이고
`orm/zone_operation_mode.py` 가 그 enum 에서 조립한다. 여기 리터럴로 적힌 것은
마이그레이션이 **그 시점의 스냅샷**이기 때문이다 — 이 레포의 마이그레이션은 앱 코드를
import 하지 않는다(그러면 나중의 enum 변경이 과거 이력을 조용히 다시 쓴다.
`20260814_0001` 이 그 이유를 적어 뒀다).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260821_0002"
down_revision: Union[str, None] = "20260821_0001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def uuid_col() -> sa.Uuid:
    return sa.Uuid()


def ts_col() -> sa.DateTime:
    """절대 시각 — 시간대를 붙인다.

    이 표의 시각 셋은 전부 *"지구 어느 순간"* 이라 오프셋을 실어야 한다. 매장 벽시계를
    담는 `zone_schedules.at`(시간대 없는 `time`)과 갈리는 자리다.
    """
    return sa.DateTime(timezone=True)


def upgrade() -> None:
    op.create_table(
        "zone_operation_modes",
        # 채번 id 다. 같은 존에 같은 뜻의 행이 여러 번 쌓이고(수동 → 자동 → 수동) 취소가
        # 그중 **행 하나**를 지목해야 한다 — 자연키로는 지목할 이름이 없다.
        sa.Column("id", uuid_col(), nullable=False),
        sa.Column("zone_id", uuid_col(), nullable=False),
        # 'AUTO' | 'MANUAL'. 정본은 도메인 `OperationMode`(위 docstring 참조).
        sa.Column("mode", sa.Text(), nullable=False),
        # 언제부터 효력인가 — 미래 값이 곧 복귀 예약이라 상한이 없다.
        sa.Column("effective_at", ts_col(), nullable=False),
        # NULL = 살아 있는 지시. 소프트 취소다.
        sa.Column("cancelled_at", ts_col(), nullable=True),
        # 누른 사람. 이관·시스템이 만든 행에는 값이 없어 nullable 이고, 이 칸으로 회원을
        # 조인하는 질의가 없어 FK 를 걸지 않는다.
        sa.Column("actor_member_id", uuid_col(), nullable=True),
        sa.Column("created_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        sa.PrimaryKeyConstraint("id", name="pk_zone_operation_modes"),
        # NO ACTION — DB 에 정리를 맡기지 않는다. 존 삭제 슬롯이 먼저 이 표를 정리한다.
        sa.ForeignKeyConstraint(
            ["zone_id"],
            ["zones.id"],
            name="fk_zone_operation_modes_zone_id_zones",
            ondelete="NO ACTION",
        ),
        sa.CheckConstraint("mode IN ('AUTO', 'MANUAL')", name="ck_zone_operation_modes_mode"),
    )
    # 존별 "앞선 마지막 지시" 탐색. 방향까지 못박는다 — 뒤집히면 별도 정렬이 붙고,
    # 그때 실패 모드는 빨간불이 아니라 느려짐이다.
    op.create_index(
        "ix_zone_operation_modes_zone_effective",
        "zone_operation_modes",
        ["zone_id", sa.text("effective_at desc")],
    )


def downgrade() -> None:
    # 인덱스는 테이블과 함께 사라진다. 이 표에 백필이 없으므로 되돌려도 잃는 것은
    # 사람이 창구로 넣은 지시뿐이고, 그때 전 존이 `AUTO` 로 읽힌다(행 0개의 답).
    op.drop_table("zone_operation_modes")
