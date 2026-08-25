"""create zone_schedules — 존마다 "언제 몇 도" 를 적을 칸을 세우고 영업시간을 옮겨 담는다

Revision ID: 20260821_0001
Revises: 20260814_0002
Create Date: 2026-08-21

**왜.** 지금 *"언제 몇 도"* 를 담는 칸은 `stores.schedule` JSONB 하나뿐이고 그것이 매장
전체를 대표한다 — 존이 둘인 매장에서 라운지와 컴퓨터존에 다른 시간표를 줄 방법이 없다.
이 마이그레이션이 그 칸을 존 축으로 세운다.

    zone_schedules   전환점 — (존, 요일, 시각) 하나가 그때부터의 설정이다

**격자가 아니라 전환점이다.** 하루를 30분 48칸으로 잘라 모든 칸에 값을 채우지 않고 값이
바뀌는 지점만 적는다. 격자에는 `06:50` 이 없어서 사장님이 말한 시각이 저장 형태 때문에
조용히 반올림된 적이 있고, *"말한 값을 그대로 쏜다"* 는 이 시스템의 전제가 거기서 깨졌다.
`at time` 이라 `07:09` 도 그대로 들어간다. **각 요일은 00:00 에 꺼진 상태로 시작한다** —
앞선 전환점이 없는 시각은 끄기이고, 그래서 자정을 넘기는 표현이 없다(24시간 영업 매장은
이 모델로 못 담는다. 격자도 못 담았으므로 잃은 것은 없지만 나중에 걸릴 자리다).

**채번 `id` 를 안 둔다.** PK 가 `(zone_id, iso_weekday, at)` 자연키다 — 이 전환점을
가리키는 FK 가 없고(이력은 좌표를 값으로 복사할 예정이다), 저장이 통짜 교체라 채번한 id 가
저장할 때마다 새로 나 안정적이지도 않다. `devices.mac_address` 가 같은 모양의 선례다.
겹침·중복을 산문이 아니라 PK 가 막는다.

**인덱스를 따로 안 만든다.** 조회가 `WHERE zone_id = ? AND iso_weekday = ? AND at <= ?
ORDER BY at DESC LIMIT 1` 이라 PK 앞머리 탐색으로 닫힌다 — `zones` 와 다른 점이다(그쪽은
`store_id` 가 PK 가 아니라 FK 인덱스를 손으로 놓아야 했다).

**CASCADE 다.** 존이 지워지면 그 시간표는 남을 이유가 없다 — 그래서 존 삭제 슬롯
(`postgres_zone_repository.delete`)이 이 테이블 때문에 늘어나지 않는다. 그 슬롯이 지는
것은 *지울 수 없어 귀속만 푸는* 참조들이고(`comfort_feedback.zone_id`, 20260814_0002),
이력 성격의 표가 뒤따라 생길 때 그쪽이 다시 늘어난다.

**이관 — `stores.schedule` 을 여기서 한 번만 읽는다.** 영업시간 구간 하나가 전환점 둘이
된다: `open` 에 켜기(설정온도), `close` 에 끄기(NULL). 그 매장의 **모든 존**에 같은
시간표를 넣는다 — 존별 차이는 우리가 추측할 수 없고 사장님이 나중에 고칠 자리다.
이 뒤로 제어도 창구도 `stores.schedule` 을 원천으로 읽지 않는다.

    실측(2026-08-21 프로덕션 전수 3매장) — `hours` 가 있는 매장은 본죽 하나다.
      본죽&비빔밥 안양성원점  월~금 07:00-14:30 · 16:00-20:00 · 토 10:00-20:00 · 23.0℃
      SOMA 12F / test        hours 0건 → 0행

    본죽은 **존당 22행**이다: 월~금은 요일마다 전환점 넷(07:00·14:30·16:00·20:00)이라
    4 × 5 = 20, 토요일이 둘(10:00·20:00)이라 22. 판 문서의 *"존당 6행"* 은 요일이 묶인
    패턴 줄(월~금 넷 · 토 둘)을 센 수이고, 이 스키마는 `iso_weekday` 가 배열이 아니라
    한 칸이라 요일마다 행이 선다.

NOTE **매장 id 도 매장 이름도 하드코딩하지 않는다.** 옮길 재료가 전부 DB 안에 있어서
(`stores.schedule`) 대상을 지목할 필요 자체가 없다 — 아래 INSERT 는 `hours` 가 있는 매장
전부에 대해 자기 값으로 돈다. `20260814_0001` 이 매장 이름 술어를 쓴 것은 그쪽의 재료(존
이름·에어컨 배치)가 DB 어디에도 없어 사람이 적어 넣어야 했기 때문이고, 여기서 같은 짓을
하면 이름 한 줄이 곧 하드코딩이다. 재료가 없는 DB(전용 테스트 DB·새 개발 DB)에서는
`hours` 가 비어 **0행**이 되어 조용히 지나간다. 존이 아직 없는 매장도 마찬가지다.

NOTE **`default_c` 가 18~30 밖이면 그 매장을 건너뛴다.** JSONB 쪽 검증은 10~40℃ 라
(`domain/models/store/values/schedule.py`) 이 표의 CHECK 보다 넓다 — 그대로 넣으면
`ck_zone_schedules_temp` 위반으로 **마이그레이션이 통째로 못 돈다.** 데이터 한 건 때문에
스키마 변경이 막히는 것이 최악이라 그 매장은 시간표 없이 시작하고, 사장님이 창구에서
채운다. `default_c` 가 없거나 NULL 인 매장도 같은 술어에 걸려 빠진다.

**어휘 리터럴에 대하여.** 아래 CHECK 의 범위 넷은 도메인 `ZoneSchedule` 이 정본이고
`orm/zone_schedule.py` 가 그 상수에서 조립한다. 여기 리터럴로 적힌 것은 마이그레이션이
**그 시점의 스냅샷**이기 때문이다 — 이 레포의 마이그레이션은 앱 코드를 import 하지 않는다
(그러면 나중의 값 변경이 과거 이력을 조용히 다시 쓴다. `20260814_0001` 이 그 이유를 적어
뒀다).
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


revision: str = "20260821_0001"
down_revision: Union[str, None] = "20260814_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def uuid_col() -> sa.Uuid:
    return sa.Uuid()


def ts_col() -> sa.DateTime:
    return sa.DateTime(timezone=True)


def weekday_col() -> sa.SmallInteger:
    return sa.SmallInteger()


def celsius_col() -> sa.SmallInteger:
    """설정 온도 — 정수 섭씨. `smallint` 로 충분하고 소수를 담지 않는다.

    `stores.schedule` 의 `default_c` 는 실수(`23.0`)지만 사장님이 고르는 값도 IR 로 나가는
    값도 정수라, 옮겨 담을 때 반올림해 정수로 굳힌다.
    """
    return sa.SmallInteger()


def clock_col() -> sa.Time:
    """벽시계 시각 — 시간대를 안 붙인다.

    매장이 문을 여는 시각은 그 매장 벽시계의 값이라 UTC 오프셋을 실을 대상이 아니다.
    `ts_col()`(timestamptz)과 갈리는 자리라 helper 를 따로 둔다.
    """
    return sa.Time(timezone=False)


def upgrade() -> None:
    # ── ① 전환점 테이블 ─────────────────────────────────────────────────────
    op.create_table(
        "zone_schedules",
        sa.Column("zone_id", uuid_col(), nullable=False),
        # 1=월 … 7=일(ISO). 레포가 이미 쓰는 말이다(`isoweekday`) — Postgres 의 `dow` 는
        # 0=일이라 한 칸 밀린다.
        sa.Column("iso_weekday", weekday_col(), nullable=False),
        sa.Column("at", clock_col(), nullable=False),
        # NULL = 끄기. 별도 플래그를 두지 않는다.
        sa.Column("setpoint_c", celsius_col(), nullable=True),
        sa.Column("updated_at", ts_col(), nullable=False, server_default=sa.text("now()")),
        # 자연키다 — 같은 존 같은 요일 같은 시각에 두 값이 못 생긴다.
        sa.PrimaryKeyConstraint("zone_id", "iso_weekday", "at", name="pk_zone_schedules"),
        sa.ForeignKeyConstraint(
            ["zone_id"],
            ["zones.id"],
            name="fk_zone_schedules_zone_id_zones",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("iso_weekday BETWEEN 1 AND 7", name="ck_zone_schedules_weekday"),
        sa.CheckConstraint(
            "setpoint_c IS NULL OR setpoint_c BETWEEN 18 AND 30",
            name="ck_zone_schedules_temp",
        ),
    )

    # ── ② 이관 — 영업시간 구간을 전환점 둘로 편다 ───────────────────────────
    # 구간 하나 → `open` 에 켜기 · `close` 에 끄기. 요일 배열을 행으로 풀어 `iso_weekday`
    # 한 칸에 담고, 그 매장의 모든 존에 같은 시간표를 넣는다.
    #
    # NOTE `DISTINCT ON` 이 PK 충돌을 막는다. `OperatingSchedule` 의 겹침 검증은 구간이
    # **맞닿는 것**(앞 구간 `close` == 뒤 구간 `open`)까지는 허용하므로 같은 좌표에
    # 끄기와 켜기가 함께 날 수 있다. 그때 남기는 것은 **켜기** 다 — 그 순간 매장은 열려
    # 있다. `setpoint_c NULLS LAST` 가 그 판정이고, 임의로 하나를 고르는 것이 아니라
    # 어느 쪽을 남기는지 정한 것이다.
    #
    # NOTE 요일 범위를 여기서 한 번 더 잰다. JSONB 안은 CHECK 로 못 지켜서 1~7 밖 값이
    # 남아 있으면 `ck_zone_schedules_weekday` 위반으로 마이그레이션이 통째로 못 돈다.
    #
    # NOTE **`24:00` 마감은 전환점을 안 만든다.** `stores.schedule` 은 자정 마감을 `"24:00"`
    # 으로 적을 수 있고(`_parse_hhmm_minutes` 의 특례) Postgres `time` 도 그 값을 받는다 —
    # 그런데 파이썬 `datetime.time` 은 24시를 표현할 수 없어서 psycopg 가 그 행을 읽는 순간
    # DataError 를 낸다(실측). 즉 저장은 되는데 그 존의 시간표를 **읽을 때마다** 터지는
    # 행이 되고, 저장이 통짜 교체라 창구로는 지우지도 못한다. 지워도 잃는 것이 없다 —
    # 각 요일이 00:00 에 꺼진 상태로 시작하므로 자정의 끄기 전환점은 어차피 닿지 않는다.
    op.execute(
        """
        INSERT INTO zone_schedules (zone_id, iso_weekday, at, setpoint_c, updated_at)
        SELECT DISTINCT ON (zone_id, iso_weekday, at)
               zone_id, iso_weekday, at, setpoint_c, now()
        FROM (
            SELECT z.id                        AS zone_id,
                   day.value::smallint         AS iso_weekday,
                   switch.at                   AS at,
                   switch.setpoint_c           AS setpoint_c
            FROM stores AS s
            JOIN zones AS z ON z.store_id = s.id
            CROSS JOIN LATERAL jsonb_array_elements(s.schedule -> 'operating' -> 'hours')
                 AS span(item)
            CROSS JOIN LATERAL jsonb_array_elements_text(span.item -> 'days') AS day(value)
            CROSS JOIN LATERAL (
                VALUES
                    (
                        (span.item ->> 'open')::time,
                        round((s.schedule -> 'temperature' ->> 'default_c')::numeric)::smallint
                    ),
                    ((span.item ->> 'close')::time, NULL::smallint)
            ) AS switch(at, setpoint_c)
            WHERE round((s.schedule -> 'temperature' ->> 'default_c')::numeric) BETWEEN 18 AND 30
              AND day.value::smallint BETWEEN 1 AND 7
              AND switch.at <> time '24:00:00'
        ) AS switches
        ORDER BY zone_id, iso_weekday, at, setpoint_c NULLS LAST
        """
    )


def downgrade() -> None:
    # 생성 역순. 옮겨 담은 전환점도 함께 사라지고 원천인 `stores.schedule` 은 그대로
    # 남는다 — 다시 upgrade 하면 같은 행이 같은 값에서 재계산된다(정보 손실 없음).
    op.drop_table("zone_schedules")
