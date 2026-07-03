"""Postgres 구현체 — ControlOverrideRepository 포트.

control_overrides 테이블에 대한 CRUD + 축 유니크 불변식 유지.

repo 경계 안전강하:
- list_* 조회 시 각 row를 ControlOverride.model_validate()로 파싱.
  ValidationError 발생 시 해당 row 스킵 + 에러 로그 (깨진 row → 전체 조회 실패 금지).
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine
from uuid6 import uuid7

from app.core.domain.models.schedule import ControlOverride
from app.core.ports.control_override_repository import ControlOverrideRepository

_logger = logging.getLogger(__name__)


def _row_to_override(row: dict) -> Optional[ControlOverride]:
    """DB row → ControlOverride. 파싱 실패 시 None."""
    try:
        payload = row.get("payload")
        if isinstance(payload, str):
            payload = json.loads(payload)

        return ControlOverride(
            id=str(row["id"]),
            store_id=str(row["store_id"]),
            kind=row["kind"],
            payload=payload,
            effective_from=row["effective_from"],
            effective_until=row["effective_until"],
            status=row["status"],
        )
    except Exception as exc:
        _logger.error(
            "ControlOverride.model_validate 실패 — row 스킵. id=%s err=%s",
            row.get("id"),
            exc,
        )
        return None


_SELECT_COLS = """
    id::text AS id,
    store_id::text AS store_id,
    kind,
    payload,
    effective_from,
    effective_until,
    status
"""


class PostgresControlOverrideRepository(ControlOverrideRepository):
    """control_overrides 테이블 Postgres 구현체."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def get_by_id(self, override_id: str) -> Optional[ControlOverride]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    f"""
                    SELECT {_SELECT_COLS}
                    FROM control_overrides
                    WHERE id = cast(:override_id as uuid)
                    """
                ),
                {"override_id": override_id},
            ).mappings().first()

        if row is None:
            return None
        return _row_to_override(dict(row))

    def list_by_store_and_statuses(
        self,
        store_id: str,
        statuses: list[str],
    ) -> list[ControlOverride]:
        if statuses:
            sql = text(
                f"""
                SELECT {_SELECT_COLS}
                FROM control_overrides
                WHERE store_id = cast(:store_id as uuid)
                  AND status = ANY(:statuses)
                ORDER BY effective_from
                """
            )
            params = {"store_id": store_id, "statuses": statuses}
        else:
            sql = text(
                f"""
                SELECT {_SELECT_COLS}
                FROM control_overrides
                WHERE store_id = cast(:store_id as uuid)
                ORDER BY effective_from
                """
            )
            params = {"store_id": store_id}

        with self.engine.connect() as conn:
            rows = conn.execute(sql, params).mappings().all()

        result = []
        for row in rows:
            override = _row_to_override(dict(row))
            if override is not None:
                result.append(override)
        return result

    def list_active_by_kinds(
        self,
        store_id: str,
        kinds: list[str],
    ) -> list[ControlOverride]:
        if not kinds:
            return []
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"""
                    SELECT {_SELECT_COLS}
                    FROM control_overrides
                    WHERE store_id = cast(:store_id as uuid)
                      AND status = 'active'
                      AND kind = ANY(:kinds)
                    ORDER BY effective_from
                    """
                ),
                {"store_id": store_id, "kinds": kinds},
            ).mappings().all()

        result = []
        for row in rows:
            override = _row_to_override(dict(row))
            if override is not None:
                result.append(override)
        return result

    def cancel(self, override_id: str) -> Optional[ControlOverride]:
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    f"""
                    UPDATE control_overrides
                    SET status = 'cancelled'
                    WHERE id = cast(:override_id as uuid)
                      AND status NOT IN ('done', 'cancelled')
                    RETURNING {_SELECT_COLS}
                    """
                ),
                {"override_id": override_id},
            ).mappings().first()

        if row is None:
            return None
        return _row_to_override(dict(row))

    def create_cancelling_axis(
        self,
        override: ControlOverride,
        axis_kinds: list[str],
    ) -> ControlOverride:
        """원자적 생성: (1) 같은 축 active 취소 → (2) INSERT → (3) 즉시 active 전이."""
        now_utc = datetime.now(timezone.utc)

        initial_status = (
            "active"
            if override.effective_from <= now_utc
            else "scheduled"
        )

        payload_json = json.dumps(override.payload) if override.payload is not None else None

        with self.engine.begin() as conn:
            # (0) store 행 잠금 — 동시 요청 직렬화 (partial unique index 보완)
            conn.execute(
                text(
                    "SELECT id FROM stores WHERE id = cast(:store_id as uuid) FOR UPDATE"
                ),
                {"store_id": override.store_id},
            )

            # (1) 축 active 취소
            if axis_kinds:
                conn.execute(
                    text(
                        """
                        UPDATE control_overrides
                        SET status = 'cancelled'
                        WHERE store_id = cast(:store_id as uuid)
                          AND status = 'active'
                          AND kind = ANY(:axis_kinds)
                        """
                    ),
                    {
                        "store_id": override.store_id,
                        "axis_kinds": axis_kinds,
                    },
                )

            # (2) INSERT (+ (3) 즉시 status 반영)
            row = conn.execute(
                text(
                    f"""
                    INSERT INTO control_overrides
                        (id, store_id, kind, payload, effective_from, effective_until, status)
                    VALUES (
                        cast(:id as uuid),
                        cast(:store_id as uuid),
                        :kind,
                        cast(:payload as jsonb),
                        :effective_from,
                        :effective_until,
                        :status
                    )
                    RETURNING {_SELECT_COLS}
                    """
                ),
                {
                    "id": str(uuid7()),
                    "store_id": override.store_id,
                    "kind": override.kind,
                    "payload": payload_json,
                    "effective_from": override.effective_from,
                    "effective_until": override.effective_until,
                    "status": initial_status,
                },
            ).mappings().first()

        if row is None:
            raise RuntimeError("control_overrides INSERT가 row를 반환하지 않았습니다")

        result = _row_to_override(dict(row))
        if result is None:
            raise RuntimeError("INSERT 후 ControlOverride 파싱 실패")
        return result
