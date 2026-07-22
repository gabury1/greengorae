"""ControlZoneRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.row_converters import _float_or_none
from app.core.ports.repositories.control_zone_repository import ControlZoneRepository


class PostgresControlZoneRepository(ControlZoneRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(store 저장소와 동형).

    읽기 전용이라 커밋하지 않는다 — `with` 종료 시 Session.close()의 암묵 rollback으로 닫힌다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def get_store_zone_temperatures(self, store_id: str) -> list[dict[str, Any]]:
        """매장 에어컨별 최신 센서 온도 반환. [{"name": str, "temp": float}, ...]."""
        with self.session_factory() as session:
            rows = (
                session.execute(
                    text(
                        """
                    SELECT DISTINCT ON (a.id)
                        a.name AS aircon_name,
                        sr.temperature AS temp
                    FROM sensor_readings sr
                    JOIN nodes n ON n.id = sr.node_id AND n.node_type = 'SENSOR_NODE'
                    JOIN aircons a ON a.id = n.aircon_id
                        AND a.store_id = cast(:store_id as uuid)
                    ORDER BY a.id, sr.measured_at DESC, sr.id DESC
                    """
                    ),
                    {"store_id": store_id},
                )
                .mappings()
                .all()
            )

        result = []
        for row in rows:
            temp = _float_or_none(row["temp"])
            if temp is not None:
                result.append({"name": row["aircon_name"], "temp": temp})
        return result
