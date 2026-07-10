"""Postgres adapter — 규칙 기반 자동제어 v1 (상태 upsert + 최근 관측 + 정책 조회).

- rule_control_state: 1매장 1행 upsert (append-only 아님 — 경량 상태라 최신본만 필요)
- sensor_readings: 노드별 최근 N개 (ix_sensor_readings_node_measured_at 활용)
- control_policies: store-level ACTIVE 정책 (aircon_id IS NULL)
"""
from __future__ import annotations

import json
import logging
from datetime import timezone
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.domain.models.control import ControlPolicy
from app.core.domain.models.rule_control import StoreRuleControlState, ZoneObservation
from app.core.ports.rule_control_repository import (
    RuleControlStateRepository,
    StorePolicyRepository,
    ZoneReadingRepository,
)

logger = logging.getLogger(__name__)


class PostgresRuleControlRepository(
    RuleControlStateRepository, ZoneReadingRepository, StorePolicyRepository
):
    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    # ── RuleControlStateRepository ──────────────────────────────────────────

    def load(self, store_id: str) -> Optional[StoreRuleControlState]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT state
                    FROM rule_control_state
                    WHERE store_id = cast(:store_id as uuid)
                    """
                ),
                {"store_id": str(store_id)},
            ).fetchone()
        if row is None:
            return None
        try:
            return StoreRuleControlState.model_validate(row[0])
        except Exception:
            # 깨진 상태는 콜드스타트로 강하 — 잘못된 상태로 제어하는 것보다 안전
            logger.error(
                "rule_control_state 파싱 실패 → 콜드스타트 강하 (store=%s)",
                store_id,
                exc_info=True,
            )
            return None

    def save(self, store_id: str, state: StoreRuleControlState) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO rule_control_state (store_id, schema_version, state, updated_at)
                    VALUES (cast(:store_id as uuid), :schema_version, cast(:state as jsonb), now())
                    ON CONFLICT (store_id) DO UPDATE SET
                        schema_version = excluded.schema_version,
                        state = excluded.state,
                        updated_at = now()
                    """
                ),
                {
                    "store_id": str(store_id),
                    "schema_version": state.schema_version,
                    "state": state.model_dump_json(),
                },
            )

    # ── ZoneReadingRepository ───────────────────────────────────────────────

    def get_recent_observations(
        self, node_ids: list[str], per_node: int = 2
    ) -> dict[str, list[ZoneObservation]]:
        if not node_ids:
            return {}
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT node_id, temperature, humidity, measured_at
                    FROM (
                        SELECT sr.node_id, sr.temperature, sr.humidity, sr.measured_at,
                               row_number() OVER (
                                   PARTITION BY sr.node_id
                                   ORDER BY sr.measured_at DESC
                               ) AS rn
                        FROM sensor_readings sr
                        WHERE sr.node_id = ANY(cast(:node_ids as uuid[]))
                    ) t
                    WHERE t.rn <= :per_node
                    ORDER BY node_id, measured_at DESC
                    """
                ),
                {"node_ids": [str(n) for n in node_ids], "per_node": per_node},
            ).fetchall()

        result: dict[str, list[ZoneObservation]] = {}
        for node_id, temperature, humidity, measured_at in rows:
            if measured_at.tzinfo is None:
                measured_at = measured_at.replace(tzinfo=timezone.utc)
            result.setdefault(str(node_id), []).append(
                ZoneObservation(
                    temperature=float(temperature) if temperature is not None else None,
                    humidity=float(humidity) if humidity is not None else None,
                    measured_at=measured_at,
                )
            )
        return result

    # ── StorePolicyRepository ───────────────────────────────────────────────

    def get_active_store_policy(self, store_id: str) -> Optional[ControlPolicy]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT id, store_id, aircon_id, name, mode, status,
                           min_target_temp, max_target_temp, default_target_temp,
                           temperature_deadband_c, min_command_interval_seconds,
                           business_hours_only, parameters, created_at, updated_at
                    FROM control_policies
                    WHERE store_id = cast(:store_id as uuid)
                      AND aircon_id IS NULL
                      AND status = 'ACTIVE'
                    ORDER BY updated_at DESC
                    LIMIT 1
                    """
                ),
                {"store_id": str(store_id)},
            ).mappings().fetchone()
        if row is None:
            return None
        data = dict(row)
        if isinstance(data.get("parameters"), str):
            data["parameters"] = json.loads(data["parameters"])
        return ControlPolicy.model_validate(data)
