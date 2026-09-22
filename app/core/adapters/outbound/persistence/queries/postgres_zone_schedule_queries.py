"""adapters/outbound · PostgresRepository — `ZoneScheduleQueries` 의 Postgres 구현.

전환점 표를 두 번 읽어 존별 투영을 세운다 — *"지금 도는 구간"* 과 *"다음 전환"* 이다. 정본
구현(`PostgresZoneScheduleRepository`)과 **파일이 갈려 있다**: import-linter 독립성 계약이
파일 단위라 서로 import 하지 않는다(`PostgresZoneQueries` ↔ `PostgresZoneRepository` 가 같은
자리·같은 근거).

## `DISTINCT ON` — 존마다 한 행만 남긴다

*"존별로 그 요일에서 앞선 마지막 전환점"* 은 존 수만큼의 `LIMIT 1` 이다. 존마다 문장을
내면 N+1 이고 그 N 은 화면이 그리는 존 수 그대로다. `DISTINCT ON (zone_id) … ORDER BY
zone_id, at DESC` 가 그것을 문장 하나로 접는다 — 정렬 선두가 `zone_id` 여야 하고 그 다음
키가 곧 *"어느 것을 남기나"* 라, 이 두 줄은 짝이다. 방향을 뒤집으면 그 요일 **첫** 전환점이
남아 화면이 아침 값을 밤에 그린다. 형제 `PostgresZoneModeQueries` 가 같은 장치를 쓴다.

같은 장치를 미래 축에 한 번 더 쓴다(`ORDER BY zone_id, at` 오름차순) — 그쪽은 *"다음
전환"* 이라 가장 이른 것이 답이다. 두 문장의 정렬 방향이 반대인 것이 실수가 아니다.

**문장 수는 존 수와 무관하게 둘이다.** 존 목록을 따로 읽지 않는 것은 포트 계약이 *"둘 중
하나라도 답이 있는 존만 낸다"* 이기 때문이다 — 시간표가 빈 존의 답은 두 칸 모두 `None`
이고, 그 줄은 없는 줄과 글자 하나까지 같다.

**`zones` 를 읽는다.** `zone_schedules` 에 `store_id` 컬럼이 없어서(D3) 매장 경계가 그
조인으로만 걸린다 — 빼면 남의 매장 존의 설정값이 그대로 딸려 나온다. 저장소 교차는
아니다: 독립성 계약의 노드는 `postgres_*` 모듈이고 `orm/*` 은 공유 헬퍼라 빠져 있다
(정본 구현 `postgres_zone_schedule_repository` 가 같은 조인을 같은 근거로 쓴다).

**업무 판정을 여기서 새로 짜지 않는다.** 두 술어의 정본은 도메인
(`ZoneScheduleService.run_of` · `.switches_after`)이고, 같은 것을 문장으로 내려도 답이
같다는 사실은 그 서비스 모듈 docstring 이 미리 적어 뒀다. 경계가 한쪽만 포함(`at <= ?`)
이고 다른 쪽은 배제(`at > ?`)인 것도 거기서 온 것이다.

**엔티티를 안 세운다.** 이 슬롯이 내는 것은 존별 투영이라 전환점 행을 통째로 복원할 일이
없고, 그래서 `support/*_row_converters` 에 공유 변환기를 두지 않았다(형제 조회 어댑터와
같은 자리).
"""

from __future__ import annotations

from datetime import time
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_schedule import ZoneScheduleRow
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.ports.contracts.zone import ZoneScheduleRunView
from app.core.ports.queries.zone_schedule_queries import ZoneScheduleQueries


class PostgresZoneScheduleQueries(ZoneScheduleQueries):
    """정본 저장소(`PostgresZoneScheduleRepository`)와 같은 `sessionmaker` 를 받는다.

    읽기 메서드뿐이라 `write_tx()` 를 쓰지 않는다 — `session_factory()` 를 직접 열어 커밋
    없이 `with` 종료 시 `Session.close()` 의 암묵적 rollback 으로 닫힌다(형제 조회 어댑터
    `PostgresZoneModeQueries` 와 같은 "메서드 하나 = Session 하나" 경계).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Zone + current run                                                   #
    # ------------------------------------------------------------------ #

    def find_runs_by_store(self, *, store_id: UUID, iso_weekday: int, at: time) -> list[ZoneScheduleRunView]:
        schedules = ZoneScheduleRow.__table__
        zones = ZoneRow.__table__
        # 매장 경계는 `zones` 조인을 지나서만 걸린다 — 이 표에 `store_id` 가 없다(D3).
        scoped = schedules.join(zones, zones.c.id == schedules.c.zone_id)

        with self.session_factory() as session:
            # 지금 도는 구간 — 그 요일에서 `at` 보다 앞선(**같은 시각 포함**) 마지막 것.
            # `kind` 를 함께 집는다(S2) — `setpoint_c` 의 널 여부로 화면이 종류를 역추론하지
            # 않게 저장값 그대로 낸다. `RULE` 은 `setpoint_c` 만으로 못 가르므로(S3) 아래에서
            # `rule` 도 같은 재료(`current_rows`)에서 함께 집는다.
            current_rows = (
                session.execute(
                    select(
                        schedules.c.zone_id,
                        schedules.c.setpoint_c,
                        schedules.c.kind,
                        schedules.c.rule,
                    )
                    .select_from(scoped)
                    .where(
                        zones.c.store_id == store_id,
                        schedules.c.iso_weekday == iso_weekday,
                        schedules.c.at <= at,
                    )
                    .order_by(schedules.c.zone_id, schedules.c.at.desc())
                    .distinct(schedules.c.zone_id)
                )
                .mappings()
                .all()
            )

            # 다음 전환 — `at` **뒤**(같은 시각 배제)의 첫 것. 화면의 *"오후 10시에 꺼져요"* 다.
            # 종류·설정 온도도 같은 행에서 집는다 — *"24℃로 바뀌어요"* 까지 한 문장으로 낸다.
            upcoming_rows = (
                session.execute(
                    select(schedules.c.zone_id, schedules.c.at, schedules.c.kind, schedules.c.setpoint_c)
                    .select_from(scoped)
                    .where(
                        zones.c.store_id == store_id,
                        schedules.c.iso_weekday == iso_weekday,
                        schedules.c.at > at,
                    )
                    .order_by(schedules.c.zone_id, schedules.c.at)
                    .distinct(schedules.c.zone_id)
                )
                .mappings()
                .all()
            )

        # 지금 칸(`kind`·`setpoint_c`)에는 지금 행의 값을, 다음 칸(`next_*`)에는 다음 행의 값을
        # 쓴다 — 서로 바꿔 집으면 화면이 다음 구간의 온도를 지금으로 그린다.
        current = {row["zone_id"]: row["setpoint_c"] for row in current_rows}
        # 지금 구간의 종류(S2). 존마다 "그 요일에서 앞선 마지막 전환점" 이 하나뿐이라
        # `setpoint_c` 와 같은 재료(`current_rows`)에서 함께 집는다.
        current_kind = {row["zone_id"]: ScheduleKind(row["kind"]) for row in current_rows}
        # 지금 구간의 규칙(S4). `JSONB(none_as_null=True)` 라 파이썬에 dict 또는 `None` 으로
        # 온다 — `ZoneScheduleRunView` 생성자가 dict 를 `ZoneScheduleRule` 로 그대로
        # 코어싱한다(`row["rule"]` 을 직접 읽는 정본 복원과 같은 자리).
        current_rule = {row["zone_id"]: row["rule"] for row in current_rows}
        upcoming = {row["zone_id"]: row for row in upcoming_rows}
        # 한쪽에만 뜬 존도 답이 있는 존이다 — 아침에 켜는 매장은 개점 전 지금 구간이 없고,
        # 마지막 전환점 뒤에는 다음이 없다. 합집합이라야 둘 다 살아 나온다.
        views = []
        for zone_id in dict.fromkeys([*current, *upcoming]):
            following = upcoming.get(zone_id)
            views.append(
                ZoneScheduleRunView(
                    zone_id=zone_id,
                    # 지금 구간이 없는 존(`current` 에 없음)도 `OFF` 다 — 그 요일의 앞선
                    # 전환점이 아예 없다는 뜻이고, 그것이 끄기 전환점과 같은 문장이다
                    # (`ZoneScheduleRunView.kind` docstring).
                    kind=current_kind.get(zone_id, ScheduleKind.OFF),
                    setpoint_c=current.get(zone_id),
                    next_switch_at=following["at"] if following is not None else None,
                    next_schedule_kind=ScheduleKind(following["kind"]) if following is not None else None,
                    next_setpoint_c=following["setpoint_c"] if following is not None else None,
                    rule=current_rule.get(zone_id),
                )
            )
        return views
