import json
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from app.core.ports.junhy_rule_control_state_repository import RuleControlStateRepository


class PostgresRuleControlStateRepository(RuleControlStateRepository):
    """rule_control_state (store_id PK, state jsonb, updated_at) — 매장당 1행 upsert."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine

    def load(self, store_id: str) -> Optional[dict]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT state FROM rule_control_state "
                    "WHERE store_id = cast(:store_id as uuid)"
                ),
                {"store_id": str(store_id)},
            ).mappings().first()
        if row is None:
            return None
        raw = row["state"]
        return raw if isinstance(raw, dict) else json.loads(raw)

    def save(self, store_id: str, state: dict) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO rule_control_state (store_id, state, updated_at) "
                    "VALUES (cast(:store_id as uuid), cast(:state as jsonb), now()) "
                    "ON CONFLICT (store_id) DO UPDATE "
                    "SET state = excluded.state, updated_at = now()"
                ),
                {"store_id": str(store_id), "state": json.dumps(state)},
            )
