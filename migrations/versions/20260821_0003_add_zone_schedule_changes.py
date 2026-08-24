"""create zone_schedule_changes — 시간표가 언제 어떻게 왜 바뀌었나를 되돌릴 수 있게 남긴다

Revision ID: 20260821_0003
Revises: 20260821_0002
Create Date: 2026-08-21

**왜.** 시간표(`20260821_0001`)와 모드(`20260821_0002`)가 섰지만 *"그 값이 왜 그렇게 됐나"*
를 적을 칸이 없다. 손님이 *"더워요"* 를 눌러 구간이 밀린 것과 운영자가 편집 창구로 고친 것이
저장 뒤에는 구분되지 않고, 무엇보다 **되돌릴 수단이 없다** — 되돌리기는 `before_c` 를
정확히 알아야 하는 작업이라 값 하나를 기억하지 못하면 원래대로 돌아갈 방법이 사라진다.

    zone_schedule_changes   이력 — 전환점 하나가 언제 무엇에서 무엇으로 바뀌었나

**로그(Loki)로 대신하지 않는다.** 실측으로 `loki.py` 에 조회 함수가 0개다(쓰기 전용)이고,
로그는 큐·백프레셔로 유실될 수 있으며 무엇보다 *"이건 이미 되돌렸다"* 는 **상태를 못
가진다** — 유실 한 건이 곧 같은 묶음을 두 번 무는 일이다. 둘은 경쟁이 아니라 역할이 다르고,
이 레포는 이미 둘 다 한다(`SaveStoreScheduleUsecase` 가 DB 저장 + `log_group="audit"`).

**좌표(`iso_weekday`·`at`)는 FK 가 아니라 값 복사다.** 이 표에서 가장 밟기 쉬운 자리라
근거를 여기 적는다 — 시간표 저장이 통짜 교체(D6)라 **매 저장마다 그 존의 전환점 전량이
delete + insert** 된다. 좌표를 `zone_schedules` 로 향하는 FK 로 걸면, 방금 남긴 이력이
다음 저장의 DELETE 에 딸려 사라지거나(CASCADE) 그 DELETE 자체를 막는다(NO ACTION) —
어느 쪽이든 이력과 저장이 서로를 못 살게 한다. 그래서 그 시점 좌표를 **그대로 베낀 값**을
든다. 전환점이 지워져도 이력은 남아야 하고, 같은 스냅샷 패턴의 선례가
`work_order_devices` 다(작업서에 등록된 그때의 장치를 참조가 아니라 값으로 든다).

**좌표가 전·후 두 벌이다.** 시간표는 전환점 하나씩 만들고 고치고 지운다(D6 정정,
2026-08-24) — 그중 *"07:00 을 06:50 으로 옮긴다"* 는 편집은 좌표가 둘이라 한 벌로는 못
적는다. 한쪽이 통째로 비어 있는 것이 생성·삭제이고, 둘 다 있고 다른 것이 이동이다.

**`kind` 는 그 관계에 붙인 이름이다.** 좌표 넷에서 유도되지만 컬럼으로 남긴다 — 추적
창구가 그대로 화면에 싣고, 읽을 때마다 넷을 비교해 이름을 다시 세우는 것보다 싸다.
*"끄기로 바꿨다"*(`UPDATED`, `after_c` 만 빔)와 *"전환점을 지웠다"*(`DELETED`, `after_at`
까지 빔)가 갈리는 자리이기도 하다.

**`store_id NOT NULL` · `zone_id NULL` 이다.** `comfort_feedback` 과 같은 패턴이다 — 존이
지워지면 귀속이 풀리지만 매장 귀속은 늘 남아 행이 미아가 되지 않는다.

NOTE **존 FK 가 `NO ACTION` 이라 이 표가 존 삭제를 막는다.** 형제 표
(`zone_operation_modes`)와 같은 자리이고 근거도 같다 — 이력은 존을 정리한다고 함께 지울
값이 아니다. 참조가 남은 채 존 DELETE 가 나가면 IntegrityError 로 번역 없는 500 이 된다.
**`postgres_zone_repository.delete` 가 이 귀속을 먼저 푸는 UPDATE 를 내야 하고, 그것은
이 판의 F1 항목이 진다.** 그 슬롯 docstring 이 이미 적어 뒀다: *"존을 참조하는 FK 가 또
늘면 그때 이 슬롯이 함께 안 바뀌는 것이 실패 지점이다."* 재는 명령은 `\\d zones` 의
'Referenced by' 절이고, 지켜야 하는 것은 그 출력과 슬롯이 발행하는 문장 목록이 짝을
이루느냐다.

NOTE **`actor_member_id` 에는 FK 를 건다** — 형제 표(`zone_operation_modes`)와 갈리는
자리다. 추적 창구가 이 칸으로 `members` 를 조인해 **이름을 함께 낸다**(*"사장님이 누른
것 vs 우리가 고친 것"* 을 사람 이름으로 가른다). 조인하는 칸에 FK 가 없으면 없는 회원을
가리키는 값이 앉아 그 조인이 조용히 빈 이름을 내고, 그때 화면은 *"누군가"* 가 고쳤다고
쓴다. 여기도 `NO ACTION` 이다 — 회원 정리가 이력을 지우면 안 된다.

**인덱스 둘.** `(zone_id, created_at DESC)` 는 되돌리기가 묻는 *"그 존의 마지막 묶음"* 을
닫고, `(group_id)` 는 묶음째 읽기를 닫는다. 방향을 `DESC` 로 박는 것이 앞엣것의 요점이다 —
뒤집히면 별도 정렬이 붙고 그때 실패 모드는 빨간불이 아니라 느려짐이다.

NOTE **`store_id` 축 인덱스는 안 놓는다.** 추적 목록(`GET /dashboard/stores/{sid}/
schedule-changes`)이 그 축인데 위 둘 중 어느 것도 안 탄다 — 알고 안 놓는 것이다. 이 표의
증가율은 편집·피드백 빈도라 낮고(같은 성격의 원장 `comfort_feedback` 이 프로덕션 전체
28건이다), 한 매장의 전량이 한 화면 분량에 가깝다. 커져서 그 목록이 느려지면 그때
`(store_id, created_at DESC)` 를 더한다 — 지금 놓으면 쓰기마다 유지비만 내고 아무도
안 탄다.

**어휘 리터럴에 대하여.** 아래 CHECK 셋의 값은 도메인(`ScheduleChangeKind` ·
`ScheduleChangeCause` · `ZoneSchedule` 의 요일 범위)이 정본이고
`orm/zone_schedule_change.py` 가 그 enum·상수에서 조립한다. 여기 리터럴로 적힌 것은
마이그레이션이 **그 시점의 스냅샷**이기 때문이다 — 이 레포의 마이그레이션은 앱 코드를
import 하지 않는다(그러면 나중의 어휘 변경이 과거 이력을 조용히 다시 쓴다.
`20260814_0001` 이 그 이유를 적어 뒀다).

NOTE **백필이 없는 것이 정상이다.** 옮겨 담을 원천이 없다 — 지금 어디에도 *"이 전환점이
언제 무엇에서 무엇으로 바뀌었다"* 가 저장돼 있지 않다. `20260821_0001` 의 이관이 만든
초기 시간표에도 이력을 지어 넣지 않는다: 그 행들은 사람이 누른 것이 아니라 옛 저장 형태를
옮긴 것이고, 되돌릴 이전 값(`before_c`)이 존재하지 않는다. 어휘에 `MIGRATION` 이 있는
것은 **다음 이관**을 위한 자리다.
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260821_0003"
down_revision: Union[str, None] = "20260821_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def uuid_col() -> sa.Uuid:
    return sa.Uuid()


def upgrade() -> None:
    op.create_table(
        "zone_schedule_changes",
        # 채번 id 다. 같은 좌표가 여러 번 바뀌므로(23 → 24 → 23) 좌표로는 행 하나를 못
        # 고르고, 추적 목록의 커서가 같은 시각 행들을 가를 동점 키로 이 칸을 쓴다.
        sa.Column("id", uuid_col(), nullable=False),
        # 되돌리기 묶음. **단건도 자기 그룹을 가진다** — 그래야 되돌리기가 "묶음이면
        # 이렇게, 단건이면 저렇게" 로 갈리지 않는다. 확장(같은 값인 다른 시간대까지 함께
        # 밀기)이 만드는 것은 행 하나가 아니라 같은 묶음을 든 여러 행이다.
        sa.Column("group_id", uuid_col(), nullable=False),
        # 매장 귀속은 늘 남는다 — 존이 지워져도 이력이 미아가 안 되는 근거다.
        sa.Column("store_id", uuid_col(), nullable=False),
        sa.Column("zone_id", uuid_col(), nullable=True),
        # 바뀐 전환점의 좌표 — FK 가 아니라 값 복사다(위 docstring). **전·후 두 벌이다**:
        # 전환점을 다른 시각으로 옮기는 편집이 한 행으로 오므로 좌표 한 벌로는 "어디서
        # 어디로" 를 못 적는다. 한쪽이 통째로 비어 있는 것이 생성(전 없음)·삭제(후 없음)다.
        sa.Column("before_iso_weekday", sa.SmallInteger(), nullable=True),
        # 시간대를 안 붙인다. 매장 벽시계의 시각이라 UTC 오프셋을 실을 값이 아니다
        # (`zone_schedules.at` 과 같은 타입이라야 좌표가 짝을 이룬다).
        sa.Column("before_at", sa.Time(), nullable=True),
        sa.Column("after_iso_weekday", sa.SmallInteger(), nullable=True),
        sa.Column("after_at", sa.Time(), nullable=True),
        # 'CREATED' | 'UPDATED' | 'MOVED' | 'DELETED'. 정본은 도메인 `ScheduleChangeKind`.
        sa.Column("kind", sa.Text(), nullable=False),
        # 바뀌기 전·후 값. NULL 은 끄기이고, `kind` 와 함께 읽어야 "끄기로 바꿨다" 와
        # "지웠다" 가 갈린다. **범위 CHECK 를 안 건다** — 안전 범위가 나중에 좁아지면
        # 범위 밖 옛 값을 든 이력이 통째로 못 읽히게 되고, 그때 잃는 것은 되돌릴 값이다.
        sa.Column("before_c", sa.SmallInteger(), nullable=True),
        sa.Column("after_c", sa.SmallInteger(), nullable=True),
        # 왜 바뀌었나. 정본은 도메인 `ScheduleChangeCause`.
        sa.Column("cause", sa.Text(), nullable=False),
        # 누른 사람. 이관·시스템이 만든 행에는 값이 없어 nullable 이다.
        sa.Column("actor_member_id", uuid_col(), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.text("now()")
        ),
        sa.PrimaryKeyConstraint("id", name="pk_zone_schedule_changes"),
        # 매장이 지워지면 그 매장의 이력도 함께 간다 — 매장은 이 표의 소유자이고, 남겨 봐야
        # 어느 매장 것인지 말할 수 없는 행이 된다(존과 갈리는 자리다).
        sa.ForeignKeyConstraint(
            ["store_id"],
            ["stores.id"],
            name="fk_zone_schedule_changes_store_id_stores",
            ondelete="CASCADE",
        ),
        # NO ACTION — 이력이라 존과 함께 지우지 않는다. 존 삭제 슬롯이 먼저 귀속을 푼다.
        sa.ForeignKeyConstraint(
            ["zone_id"],
            ["zones.id"],
            name="fk_zone_schedule_changes_zone_id_zones",
            ondelete="NO ACTION",
        ),
        # 추적 창구가 이 칸으로 이름을 조인한다 — 그래서 형제 표와 달리 FK 가 있다.
        sa.ForeignKeyConstraint(
            ["actor_member_id"],
            ["members.id"],
            name="fk_zone_schedule_changes_actor_member_id_members",
            ondelete="NO ACTION",
        ),
        sa.CheckConstraint(
            "kind IN ('CREATED', 'UPDATED', 'MOVED', 'DELETED')",
            name="ck_zone_schedule_changes_kind",
        ),
        sa.CheckConstraint(
            "cause IN ('FEEDBACK', 'FEEDBACK_EXPAND', 'OPERATOR', 'REVERT', 'MIGRATION')",
            name="ck_zone_schedule_changes_cause",
        ),
        sa.CheckConstraint(
            "(before_iso_weekday IS NULL OR before_iso_weekday BETWEEN 1 AND 7)"
            " AND (after_iso_weekday IS NULL OR after_iso_weekday BETWEEN 1 AND 7)",
            name="ck_zone_schedule_changes_weekday",
        ),
        # 좌표 한 벌은 요일과 시각이 **함께** 있거나 함께 없다. 반쪽만 든 행은 좌표가
        # 아니라 파편이라, 되돌리기가 무엇을 되세울지 못 정한다.
        sa.CheckConstraint(
            "(before_iso_weekday IS NULL) = (before_at IS NULL)"
            " AND (after_iso_weekday IS NULL) = (after_at IS NULL)",
            name="ck_zone_schedule_changes_coordinate_pair",
        ),
        # 양쪽이 다 비면 아무 일도 안 일어난 이력이다.
        sa.CheckConstraint(
            "before_at IS NOT NULL OR after_at IS NOT NULL",
            name="ck_zone_schedule_changes_coordinate_present",
        ),
    )
    # 되돌리기가 묻는 "그 존의 마지막 묶음". 방향까지 못박는다.
    op.create_index(
        "ix_zone_schedule_changes_zone_created",
        "zone_schedule_changes",
        ["zone_id", sa.text("created_at desc")],
    )
    # 묶음째 읽기·묶음째 되돌리기가 이 축이다.
    op.create_index("ix_zone_schedule_changes_group", "zone_schedule_changes", ["group_id"])


def downgrade() -> None:
    # 인덱스는 테이블과 함께 사라진다. 이 표에 백필이 없으므로 되돌려도 잃는 것은 사람이
    # 창구로 만든 이력뿐이고, 그때 되돌리기와 추적 창구가 함께 설 자리를 잃는다.
    op.drop_table("zone_schedule_changes")
