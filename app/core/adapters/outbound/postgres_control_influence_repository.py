"""Postgres 구현체 — ControlInfluenceRepository 포트.

aircon_zone_influence 테이블에서 매장별 is_active 영향행(w_ij)을 조회한다.

repo 경계 안전강하:
- 각 row를 AirconZoneInfluence로 파싱. 실패 시 해당 row 스킵 + 에러 로그
  (깨진 row 하나로 전체 조회 실패 금지 — build_initial_state가 seed 폴백하도록).
"""
from __future__ import annotations

import logging
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.domain.models.control import AirconZoneInfluence
from app.core.ports.control_influence_repository import ControlInfluenceRepository

_logger = logging.getLogger(__name__)


def _row_to_influence(row: dict) -> Optional[AirconZoneInfluence]:
    try:
        return AirconZoneInfluence(
            aircon_id=row["aircon_id"],
            sensor_node_id=row["sensor_node_id"],
            w_ij=float(row["w_ij"]),
        )
    except Exception as exc:
        _logger.error(
            "AirconZoneInfluence 파싱 실패 — row 스킵. id=%s err=%s",
            row.get("id"),
            exc,
        )
        return None


class PostgresControlInfluenceRepository(ControlInfluenceRepository):
    """aircon_zone_influence 테이블 Postgres 구현체."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def load_active_influences_by_store(self, store_id: str) -> list[AirconZoneInfluence]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT
                        id::text AS id,
                        aircon_id::text AS aircon_id,
                        sensor_node_id::text AS sensor_node_id,
                        w_ij
                    FROM aircon_zone_influence
                    WHERE store_id = cast(:store_id as uuid)
                      AND is_active
                    """
                ),
                {"store_id": store_id},
            ).mappings().all()

        result: list[AirconZoneInfluence] = []
        for row in rows:
            influence = _row_to_influence(dict(row))
            if influence is not None:
                result.append(influence)
        return result
