"""adapters/outbound · PostgresRepository — `ZoneOperationModeRepository` 포트의 Postgres 구현."""

from __future__ import annotations

from datetime import datetime
from typing import Optional
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_operation_mode import ZoneOperationModeRow
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.zone.operation_mode import ZoneOperationMode
from app.core.ports.repositories.zone_operation_mode_repository import ZoneOperationModeRepository


class PostgresZoneOperationModeRepository(ZoneOperationModeRepository):
    """메서드 하나 = `Session` 하나(open → commit/rollback → close).

    쓰기 메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()` 를 직접 열어 커밋 없이 `with` 종료 시
    `Session.close()` 의 암묵적 rollback 으로 닫는다 — **어느 헬퍼를 쓰는지가 곧 그
    메서드의 읽기/쓰기 구분이다**(형제 어댑터들과 같은 규율). `schedule` 은 락 SELECT →
    시계 SELECT → 미래 행 SELECT → UPDATE → INSERT 를 그 한 세션 안에서 낸다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _mode(row: RowMapping) -> ZoneOperationMode:
        """행 → `ZoneOperationMode` **정본 복원**. 저장값 그대로 세운다.

        `support/zone_row_converters.py` 로 올리지 않는다 — 그 파일이 존재하는 이유는 같은
        행 모양을 **두 갈래**(정본 저장소·조회 구현)가 세워서인데, 모드 축의 조회 갈래
        (`PostgresZoneModeQueries`)는 엔티티를 안 세운다: 그쪽이 내는 것은 존별 투영이라
        지시 행을 통째로 복원할 일이 없다. 둘째 갈래가 서는 날 그때 올린다.

        `mode` 는 저장에서 `Text` 이고 엔티티에서 `OperationMode` 다 — 그 번역은 pydantic 이
        어휘 값으로 세우며, 어휘 밖 문자열은 저장 CHECK 가 이미 막았다.
        """
        return ZoneOperationMode(
            id=row["id"],
            zone_id=row["zone_id"],
            mode=row["mode"],
            effective_at=row["effective_at"],
            cancelled_at=row["cancelled_at"],
            actor_member_id=row["actor_member_id"],
            created_at=row["created_at"],
        )

    # ------------------------------------------------------------------ #
    # 조회                                                                 #
    # ------------------------------------------------------------------ #

    def find_effective(self, *, zone_id: UUID, now: datetime) -> Optional[ZoneOperationMode]:
        modes = ZoneOperationModeRow.__table__
        # 술어와 정렬이 도메인 판정(`ZoneModeService.resolve_mode`)과 한 글자씩 짝이다 —
        # 살아 있고, 이미 효력이 시작됐고(같은 순간을 포함한다), 그중 가장 늦은 것.
        # 인덱스 `ix_zone_operation_modes_zone_effective` 가 `(zone_id, effective_at desc)`
        # 앞머리라 이 문장이 그대로 탄다.
        statement = (
            select(modes)
            .where(
                modes.c.zone_id == zone_id,
                modes.c.cancelled_at.is_(None),
                modes.c.effective_at <= now,
            )
            .order_by(modes.c.effective_at.desc())
            .limit(1)
        )
        with self.session_factory() as session:
            row = session.execute(statement).mappings().one_or_none()
        # 행이 없으면 `None` 이다 — 여기서 `AUTO` 행을 지어 돌려주지 않는다(포트 docstring).
        return None if row is None else self._mode(row)

    def find_effective_for_zones(
        self, *, zone_ids: list[UUID], now: datetime
    ) -> dict[UUID, ZoneOperationMode]:
        if not zone_ids:
            return {}
        modes = ZoneOperationModeRow.__table__
        # 술어 셋은 `find_effective` 와 같고, 존마다 가장 늦은 한 행을 `DISTINCT ON` 으로 고른다.
        statement = (
            select(modes)
            .where(
                modes.c.zone_id.in_(zone_ids),
                modes.c.cancelled_at.is_(None),
                modes.c.effective_at <= now,
            )
            .order_by(modes.c.zone_id, modes.c.effective_at.desc())
            .distinct(modes.c.zone_id)
        )
        with self.session_factory() as session:
            rows = session.execute(statement).mappings().all()
        # 지시가 없는 존은 키가 없다 — `AUTO` 행을 지어 넣지 않는다.
        return {row["zone_id"]: self._mode(row) for row in rows}

    # ------------------------------------------------------------------ #
    # 예약 — 미래 행 취소 + 삽입을 한 트랜잭션으로                          #
    # ------------------------------------------------------------------ #

    def schedule(self, *, zone_id: UUID, rows: list[ZoneOperationMode]) -> list[ZoneOperationMode]:
        """살아 있는 미래 행을 접고 새 지시를 저장한다 — 존 잠금부터 삽입까지 한 트랜잭션.

        (1) 존을 잠근다. 0행이면 즉시 빈 목록이고 아래 어떤 문장도 발행되지 않는다 —
            없는 존에 지시를 저장하면 FK 가 막지만, 그 전에 락이 없으면 동시 예약 둘이 서로의
            미래 행을 못 본다(모듈 docstring 의 "락 순서").
        (2) 트랜잭션 시계를 **한 번** 읽는다. 이 값 하나가 아래 두 자리에 함께 쓰인다.
        (3) 살아 있는 미래 행을 읽어 **엔티티 전이**(`ZoneOperationMode.cancel`)로 접는다.
            SQL 로 `cancelled_at` 을 바로 찍지 않는 이유는 그 엔티티가 적어 뒀다 — 그 전이가
            멱등이고 *"처음 취소된 시각"* 을 지키는 유일한 자리다.
        (4) 접힌 것을 **문장 하나**로 되쓴다. 값이 전부 같은 시각이라 행마다 왕복할 이유가
            없고, 술어가 식별자 목록이라 (3)에서 본 행 밖으로 번지지 않는다.
        (5) 새 지시 삽입 — 문장 하나. 복귀 예약이 있으면 지금 행과 미래 행이 한 목록이다.

        빈 목록을 받으면 INSERT 를 **발행하지 않는다.** `VALUES` 가 비어 있는 INSERT 는
        SQL 로 성립하지 않으므로 표현식을 만들 수 없다 — 그때 이 호출의 뜻은 (3)·(4)로 이미
        완결된 *"예약 취소"* 다.
        """
        modes = ZoneOperationModeRow.__table__
        zones = ZoneRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 존 락. 매장 술어는 여기 없다 — 존 소유 확인은 창구가 진다(포트 docstring).
            #     NOTE 강도가 `FOR NO KEY UPDATE` 다(`key_share=True`). `FOR UPDATE` 로
            #     잡으면 같은 존을 가리키는 자식 FK INSERT 가 커밋까지 줄을 서고, 그
            #     INSERT 를 먼저 낸 트랜잭션이 이 락으로 올라오는 경로에서 KEY SHARE
            #     승격이 겹쳐 데드락이 난다. 낮춰도 존 삭제 차단과 동시 예약 직렬화는
            #     그대로다 — 근거와 실측은 모듈 docstring 의 "락 강도" 절에 있다.
            locked = (
                session.execute(
                    select(zones.c.id).where(zones.c.id == zone_id).with_for_update(key_share=True)
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                # 부재를 예외가 아니라 값으로 말한다 — 번역은 창구가 진다(포트 docstring).
                return []

            # (2) 트랜잭션 시계. 술어와 스탬프가 같은 값을 봐야 그 사이에 창이 없다.
            now = session.execute(select(func.now())).scalar_one()

            # (3) 살아 있는 **미래** 행만 접는다. 이미 효력이 시작된 행은 예약이 아니라
            #     일어난 일이라 손대지 않는다 — 접으면 이력이 사라진다.
            live = (
                session.execute(
                    select(modes).where(
                        modes.c.zone_id == zone_id,
                        modes.c.cancelled_at.is_(None),
                        modes.c.effective_at > now,
                    )
                )
                .mappings()
                .all()
            )
            cancelled = []
            for row in live:
                reservation = self._mode(row)
                reservation.cancel(now=now)
                cancelled.append(reservation)

            # (4) 접힌 행들을 문장 하나로. 값은 전이가 저장한 것이지 여기서 지은 것이 아니다.
            if cancelled:
                session.execute(
                    update(modes)
                    .where(modes.c.id.in_([reservation.id for reservation in cancelled]))
                    .values(cancelled_at=cancelled[0].cancelled_at)
                )

            if not rows:
                return []

            # (5) 새 지시 삽입 — `zone_id` 는 **인자**에서 온다: 엔티티가 든 값을 쓰면 (1)에서
            #     잠근 존 밖으로 지시가 저장돼, 한 호출이 두 존의 모드를 움직인다.
            #     `created_at` 은 넣지 않는다 — `server_default now()` 가 (2)와 같은 트랜잭션
            #     시계를 찍는다(모듈 docstring 의 "시계가 하나다").
            inserted = (
                session.execute(
                    pg_insert(modes)
                    .values(
                        [
                            {
                                "id": directive.id,
                                "zone_id": zone_id,
                                "mode": directive.mode.value,
                                "effective_at": directive.effective_at,
                                "cancelled_at": directive.cancelled_at,
                                "actor_member_id": directive.actor_member_id,
                            }
                            for directive in rows
                        ]
                    )
                    .returning(*modes.c)
                )
                .mappings()
                .all()
            )
        # 저장된 행으로 재구성해 돌려준다(입력 목록이 아니다) — `created_at` 이 DB 것이라
        # 되읽지 않으면 응답이 앱이 지은 시각을 말하게 된다. 순서는 `VALUES` 순서라 호출자가
        # 준 차례 그대로이고, 그 차례를 여기서 다시 정하지 않는다: 지금 행과 복귀 행이
        # 짝으로 오는 목록이라 준 순서가 곧 뜻이다.
        return [self._mode(row) for row in inserted]
