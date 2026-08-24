"""`ZoneScheduleChangeQueries` 의 Postgres 구현.

이력 표에 존 이름과 회원 이름을 얹어 한 페이지를 낸다. 정본 구현
(`PostgresZoneScheduleChangeRepository`)과 **파일이 갈려 있다** — import-linter 독립성 계약이
파일 단위라 서로 import 하지 않는다(`PostgresZoneQueries` ↔ `PostgresZoneRepository` 가 같은
자리·같은 근거).

## 조인 둘 다 왼쪽이다

`zones` 도 `members` 도 `outerjoin` 이다. 안쪽 조인으로 바꾸면 **존이 지워진 이력과 누른
사람이 없는 이력이 목록에서 통째로 사라진다** — 앞엣것은 `zone_id` 가 NULL 인 행(존 삭제
슬롯이 귀속을 푼 결과)이고, 뒤엣것은 이관·시스템이 만든 행이다. 둘 다 정상 상태이며,
이력을 남긴 이유가 *"지워진 뒤에도 무엇이 있었는지 안다"* 라 그 두 부류가 빠지면 표가 자기
목적을 잃는다. 조인 방향 하나가 그 갈림이라 계약 테스트가 문장을 문자열로 못박는다.

## keyset 커서 — `(created_at DESC, id DESC)`

정렬과 keyset 술어가 **같은 튜플·같은 방향**이다. 그래서 술어가 튜플 비교 한 줄로 닫힌다:
`(created_at, id) < (:created_at, :id)`. 형제 조회 구현
(`PostgresFeedbackQueries.list_recent_event_sources`)이 같은 자리에서 `or_` 로 푼 것은 그쪽
정렬이 **혼합 방향**이라서다(`created_at` 은 DESC, 동점 두 칸은 ASC) — 그 모양에서는 단일
튜플 비교가 동점 구간을 반대로 판정한다. 방향을 한쪽으로 맞춘 여기서는 그 함정이 없고,
대신 **정렬을 하나라도 ASC 로 바꾸면 이 술어가 조용히 어긋난다.**

동점 키가 이 표에서는 필수다 — 한 묶음의 행들이 전부 같은 `created_at` 을 갖는다(한
트랜잭션의 DB 시계 하나). `created_at` 만으로 정렬하면 그 안의 차례를 Postgres 가 약속하지
않아 페이지 경계에서 행이 겹치거나 빠진다.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.member import MemberRow
from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_schedule_change import ZoneScheduleChangeRow
from app.core.ports.contracts.zone import ZoneScheduleChangeView
from app.core.ports.queries.zone_schedule_change_queries import ZoneScheduleChangeQueries


class PostgresZoneScheduleChangeQueries(ZoneScheduleChangeQueries):
    """정본 저장소(`PostgresZoneScheduleChangeRepository`)와 같은 `sessionmaker` 를 받는다.

    전부 읽기 메서드라 `write_tx()` 를 쓰지 않는다 — `session_factory()` 를 직접 열어
    커밋 없이 `with` 종료 시 `Session.close()` 의 암묵적 rollback 으로 닫힌다(정본 쪽
    "메서드 하나 = Session 하나" 경계 그대로).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # 추적 목록                                                            #
    # ------------------------------------------------------------------ #

    def list_changes(
        self,
        *,
        store_id: UUID,
        limit: int,
        after: tuple[datetime, UUID] | None,
    ) -> list[ZoneScheduleChangeView]:
        changes = ZoneScheduleChangeRow.__table__
        zones = ZoneRow.__table__
        members = MemberRow.__table__

        statement = select(
            changes.c.id,
            changes.c.group_id,
            changes.c.zone_id,
            zones.c.name.label("zone_name"),
            changes.c.before_iso_weekday,
            changes.c.before_at,
            changes.c.after_iso_weekday,
            changes.c.after_at,
            changes.c.kind,
            changes.c.before_c,
            changes.c.after_c,
            changes.c.cause,
            changes.c.actor_member_id,
            members.c.name.label("actor_name"),
            changes.c.created_at,
        ).select_from(
            # 둘 다 왼쪽 조인이다 — 안쪽으로 바꾸면 존이 지워진 이력과 시스템이 만든 이력이
            # 목록에서 사라진다(모듈 docstring).
            changes.outerjoin(zones, zones.c.id == changes.c.zone_id).outerjoin(
                members, members.c.id == changes.c.actor_member_id
            )
        )
        # 경계 술어는 이 표의 컬럼 하나다 — 조인으로 걸지 않는다. `zones` 를 지나 걸면 존이
        # 지워진 이력이 경계 밖으로 밀려나 목록에서 사라진다(`zone_id` 가 NULL 이라 조인이
        # 매장을 못 준다). 매장 귀속이 이 표에 직접 있는 이유가 그것이다.
        statement = statement.where(changes.c.store_id == store_id)

        if after is not None:
            after_created_at, after_id = after
            # NOTE **정렬 튜플과 keyset 튜플은 같아야 한다.** 아래 `order_by` 와 이 비교가
            # 같은 두 칸·같은 방향(DESC)이라 튜플 비교 한 줄로 닫힌다 — 하나라도 ASC 로
            # 바꾸면 동점 구간에서 판정이 뒤집혀 행이 겹치거나 빠진다.
            statement = statement.where(
                tuple_(changes.c.created_at, changes.c.id) < tuple_(after_created_at, after_id)
            )

        statement = statement.order_by(changes.c.created_at.desc(), changes.c.id.desc()).limit(limit)

        with self.session_factory() as session:
            rows = session.execute(statement).mappings().all()

        return [
            ZoneScheduleChangeView(
                id=row["id"],
                group_id=row["group_id"],
                zone_id=row["zone_id"],
                # 존이 지워졌으면 조인이 아무것도 안 준다 — 이름 없는 줄이 정상이다.
                zone_name=row["zone_name"],
                before_iso_weekday=row["before_iso_weekday"],
                before_at=row["before_at"],
                after_iso_weekday=row["after_iso_weekday"],
                after_at=row["after_at"],
                kind=row["kind"],
                before_c=row["before_c"],
                after_c=row["after_c"],
                cause=row["cause"],
                actor_member_id=row["actor_member_id"],
                actor_name=row["actor_name"],
                created_at=row["created_at"],
            )
            for row in rows
        ]
