"""존마다 이레의 `00:00` 전환점을 채운다 — 요일 경계를 규칙에서 데이터로 옮긴다

Revision ID: 20260916_0001
Revises: 20260915_0002
Create Date: 2026-09-16

**왜.** 시간표에는 날짜가 없고 요일만 있어서, 지금까지 *"그 요일에 앞선 전환점이 없다"* 를
판정이 끄기로 읽었다(`zone_schedule_service.run_of`). 발사가 **매 틱 지금 값을 다시 쏘는**
쪽으로 바뀌자 그 규칙이 자정 직후에 드러난다 — 전날 20:00 켜기가 마지막인 존은 자정을 넘기는
첫 틱에 끄기가 나가고, 그날 첫 전환점이 올 때까지 5분마다 계속 꺼진다. **전환점에서만 쏘던**
때는 전환점이 없으면 아무것도 안 나갔으므로 안 보이던 자리다.

경계를 코드가 아니라 **데이터로** 세운다(2026-09-16 은수 결정). 모든 존이 7요일 각각에
`00:00` 전환점을 하나씩 갖는다. 이 뒤로 새 존은 생성 창구가 함께 세우고
(`CreateZoneUsecase`), 그 칸을 지우거나 옮기는 편집은 저장 창구가 거절한다
(`SaveZoneScheduleUsecase` · `ZoneErrorCode.ZONE_SCHEDULE_DAY_START_UNDELETABLE`).
**같은 불변식을 지는 자리가 셋이고** 이 문장이 그중 하나다 — 나머지 둘이 방금 적은 두 창구고,
셋을 묶는 정본은 `ZoneSchedule` 모듈 docstring 이다.
**값 바꾸기는 막지 않는다** — 24시간 영업 매장이 그 칸을 켜기로 돌리는 것이 정상 편집이다.

**값은 끄기(`setpoint_c IS NULL`)로 박는다.** 지금 코드가 자정에 내리는 판정과 같은 값이라,
채우는 것 자체로 어느 존의 동작도 안 바뀐다. 시간표가 없는 존도 마찬가지다 — 옛 판정도
끄기였다.

**이미 그 좌표에 전환점이 있는 존은 안 건드린다**(`ON CONFLICT DO NOTHING`). 그 존은 점주나
운영자가 이미 자정 값을 정한 것이고, 여기서 덮으면 사람이 고른 값이 조용히 끄기가 된다.

**시간표가 있든 없든 모든 존이 대상이다** — `zones` 를 훑지 `zone_schedules` 를 훑지 않는다.
비어 있는 존이야말로 자정 판정에 걸리는 존이라, 그쪽을 빼면 이 마이그레이션의 요점이 빠진다.

    실측(2026-09-16 프로덕션) — `zones` 표도 `zone_schedules` 표도 **아직 없다**
    (그 DB 의 alembic 리비전은 `20260813_0001`). 즉 프로덕션에서 이 마이그레이션의 대상은
    0건이고, 행이 있는 것은 로컬과 시험 환경뿐이다.

**이력(`zone_schedule_changes`)을 안 쓴다.** 이 일곱 행은 누군가의 편집이 아니라 존의 모양
자체다 — 이력을 남기면 아무도 안 고친 일곱 줄이 존마다 추적 화면 맨 앞에 선다. 존을 새로
여는 창구도 같은 이유로 이력을 안 남긴다(`CreateZoneUsecase.execute` docstring).

NOTE **`downgrade` 가 무엇을 되돌리고 무엇을 못 되돌리나.** 아무것도 안 되돌린다 — 아래
`downgrade` 는 비어 있다.

  · **못 되돌리는 것**: 이 마이그레이션이 세운 행과 사람이 세운 행이 **구별되지 않는다.**
    좌표도 값도 같고(`00:00` · `setpoint_c IS NULL`), 이력도 안 남겼으니 출처를 물을 표가
    없다. `00:00` 행을 싸잡아 지우면 점주가 직접 정한 자정 값까지 함께 사라진다 —
    되돌림이 복구가 아니라 손실이 되는 자리라 아무것도 안 지운다(`20260804_0001` 이 같은
    모양·같은 근거로 `downgrade` 를 비워 뒀다).
  · **되돌아가도 깨지지 않는 것**: 남은 `00:00` 행은 옛 코드에서도 정상 전환점이다. 값이
    끄기라 *"앞선 전환점이 없으면 끄기"* 와 같은 답을 내므로, 코드만 되돌려도 동작이
    안 바뀐다.
  · 정말 지워야 하면 사람이 좁혀서 친다. 지우기 전에 무엇이 지워지는지 먼저 세라:
        select count(*) from zone_schedules where at = time '00:00';
        select count(*) from zone_schedules where at = time '00:00' and setpoint_c is not null;
    (뒤엣것은 **사람이 값을 정한 자정 칸**이다 — 지우면 안 되는 쪽이다.)
"""

from typing import Sequence, Union

from alembic import op


revision: str = "20260916_0001"
down_revision: Union[str, None] = "20260915_0002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


# 존 × 요일 일곱. `generate_series` 가 요일 축을 낳고, `ON CONFLICT` 가 이미 있는 좌표를
# 그대로 둔다 — 충돌 대상을 PK 컬럼으로 적어 *"어느 유일성과 부딪혔나"* 를 문장이 말하게
# 한다(`DO NOTHING` 만 적으면 나중에 제약이 늘어도 조용히 삼킨다). 같은 문장을 몇 번 돌려도
# 결과가 같다(멱등).
#
# `memo` 는 안 싣는다 — 안 적은 전환점이 정상이고 NULL 이 그 뜻이다(`20260915_0002`).
# `updated_at` 은 컬럼 기본값 `now()` 가 채운다.
#
# **모듈 상수로 둔 것은 통합 테스트가 이 문장을 그대로 돌려 보기 위해서다**
# (`tests/integration/test_zone_schedule_day_start_migration_db.py`). 표를 만드는
# 마이그레이션과 달리 이쪽은 **행을 옮기는** 일이라, 이미 적용된 DB 를 보는 것만으로는
# *"이미 있던 자정 값을 안 건드렸나"* 를 못 잰다 — 새 존을 심고 이 문장을 다시 돌려야 그
# 갈래가 실제로 선다. 테스트가 SQL 을 베껴 적으면 그 사본이 두 벌째 정본이 된다.
BACKFILL_SQL = """
    INSERT INTO zone_schedules (zone_id, iso_weekday, at, setpoint_c)
    SELECT z.id, day.value::smallint, time '00:00', NULL
    FROM zones AS z
    CROSS JOIN generate_series(1, 7) AS day(value)
    ON CONFLICT (zone_id, iso_weekday, at) DO NOTHING
"""


def upgrade() -> None:
    op.execute(BACKFILL_SQL)


def downgrade() -> None:
    # 되돌리지 않는다 — 모듈 docstring 의 NOTE. 이 마이그레이션이 세운 행과 사람이 세운
    # 행이 구별되지 않아, 지우는 것이 복구가 아니라 손실이다.
    pass
