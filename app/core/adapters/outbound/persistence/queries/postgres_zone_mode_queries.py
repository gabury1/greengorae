"""adapters/outbound · PostgresRepository — `ZoneModeQueries` 의 Postgres 구현.

존 목록 한 벌과 지시 표 두 벌을 읽어 존별 투영을 세운다. 정본 구현
(`PostgresZoneOperationModeRepository`)과 **파일이 갈려 있다** — import-linter 독립성
계약이 파일 단위라 서로 import 하지 않는다(`PostgresZoneQueries` ↔
`PostgresZoneRepository` 가 같은 자리·같은 근거).

## `DISTINCT ON` — 존마다 한 행만 남긴다

*"존별로 앞선 마지막 살아 있는 지시"* 는 존 수만큼의 `LIMIT 1` 이다. 존마다 문장을 내면
N+1 이고, 그 N 은 화면이 그리는 존 수 그대로다. Postgres 의 `DISTINCT ON (zone_id) …
ORDER BY zone_id, effective_at DESC` 가 그것을 문장 하나로 접는다 — 정렬 선두가
`zone_id` 여야 하고 그 다음 키가 곧 *"어느 것을 남기나"* 라, 이 두 줄은 짝이다. 방향을
뒤집으면 가장 **이른** 지시가 남아 화면이 어제의 모드를 그린다.

같은 장치를 미래 축에 한 번 더 쓴다(`ORDER BY zone_id, effective_at` 오름차순) — 그쪽은
*"다음 전환"* 이라 가장 이른 것이 답이다. 두 문장의 정렬 방향이 반대인 것이 실수가 아니다.

**엔티티를 안 세운다.** 이 슬롯이 내는 것은 존별 투영이라 지시 행을 통째로 복원할 일이
없고, 그래서 `support/*_row_converters` 에 공유 변환기를 두지 않았다(정본 어댑터의 `_mode`
docstring 이 짝이다).

**`AUTO` 기본값을 여기서도 쓴다.** 지시가 하나도 없는 존은 목록에서 빠지지 않고 `AUTO` 로
뜬다 — 그 규칙의 정본은 도메인(`zone_mode_service.resolve_mode`)이고 여기는 조인 바깥쪽
(존 전량)을 주어로 삼는 것으로 같은 답을 낸다.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_operation_mode import ZoneOperationModeRow
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.ports.contracts.zone import ZoneWithModeView
from app.core.ports.queries.zone_mode_queries import ZoneModeQueries


class PostgresZoneModeQueries(ZoneModeQueries):
    """정본 저장소(`PostgresZoneOperationModeRepository`)와 같은 `sessionmaker` 를 받는다.

    전부 읽기 메서드라 `write_tx()` 를 쓰지 않는다 — `session_factory()` 를 직접 열어
    커밋 없이 `with` 종료 시 `Session.close()` 의 암묵적 rollback 으로 닫힌다(정본 쪽
    "메서드 하나 = Session 하나" 경계 그대로).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Zone + operation mode                                                #
    # ------------------------------------------------------------------ #

    def find_modes_by_store(self, *, store_id: UUID, now: datetime) -> list[ZoneWithModeView]:
        # N+1 회피: 존 목록 1쿼리 + 현재 지시 1쿼리 + 다음 예약 1쿼리로 당겨 파이썬에서
        # 조립한다(`PostgresZoneQueries.find_zones_with_aircons` 와 같은 모양).
        zones = ZoneRow.__table__
        modes = ZoneOperationModeRow.__table__
        with self.session_factory() as session:
            zone_rows = (
                session.execute(
                    select(zones.c.id, zones.c.name)
                    .where(zones.c.store_id == store_id)
                    .order_by(zones.c.created_at)
                )
                .mappings()
                .all()
            )

            if not zone_rows:
                # 존이 없으면(매장이 없어도 마찬가지) 지시 조회를 발행하지 않는다.
                return []

            zone_ids = [row["id"] for row in zone_rows]

            # 지금 도는 모드 — 살아 있고 이미 효력이 시작된 것 중 **가장 늦은** 것.
            # 술어 셋이 정본 슬롯(`find_effective`)과 같은 것이라 두 경로의 답이 갈리지 않는다.
            current_rows = (
                session.execute(
                    select(modes.c.zone_id, modes.c.mode, modes.c.effective_at)
                    .where(
                        modes.c.zone_id.in_(zone_ids),
                        modes.c.cancelled_at.is_(None),
                        modes.c.effective_at <= now,
                    )
                    .order_by(modes.c.zone_id, modes.c.effective_at.desc())
                    .distinct(modes.c.zone_id)
                )
                .mappings()
                .all()
            )

            # 다음 전환 — 살아 있는 **미래** 지시 중 가장 **이른** 것. 화면의 "20:00 까지" 다.
            upcoming_rows = (
                session.execute(
                    select(modes.c.zone_id, modes.c.effective_at)
                    .where(
                        modes.c.zone_id.in_(zone_ids),
                        modes.c.cancelled_at.is_(None),
                        modes.c.effective_at > now,
                    )
                    .order_by(modes.c.zone_id, modes.c.effective_at)
                    .distinct(modes.c.zone_id)
                )
                .mappings()
                .all()
            )

        current = {row["zone_id"]: row for row in current_rows}
        until = {row["zone_id"]: row["effective_at"] for row in upcoming_rows}

        views: list[ZoneWithModeView] = []
        for row in zone_rows:
            # 지시가 없는 존은 `AUTO` 이고 시작점이 없다 — 없는 시각을 지어 넣지 않는다.
            effective = current.get(row["id"])
            views.append(
                ZoneWithModeView(
                    zone_id=row["id"],
                    zone_name=row["name"],
                    mode=effective["mode"] if effective is not None else OperationMode.AUTO,
                    effective_at=effective["effective_at"] if effective is not None else None,
                    until=until.get(row["id"]),
                )
            )
        return views
