"""Postgres adapter for ControllerStateRepository (Phase 1B).

Append-only snapshot log: every save() inserts a new row; no UPDATE ever.
load() returns the most-recent snapshot for (store_id, algorithm_id).
"""
from __future__ import annotations

import json
from typing import Optional

from sqlalchemy import text
from sqlalchemy.engine import Engine

from greengorae_control import ControllerState
from greengorae_control.serialization import state_from_dict, state_to_dict

from app.core.ports.controller_state_repository import ControllerStateRepository


class PostgresControllerStateRepository(ControllerStateRepository):
    """Phase 1B: Postgres 영속화 (append-only snapshot log).

    algorithm_id는 생성 시 바인딩된다 (port 시그니처 load/save는 불변).
    store_id 컬럼은 uuid 타입(FK stores.id)이라, 바인딩된 문자열을
    SQL에서 `cast(:store_id as uuid)`로 캐스트한다. 실 store_id는 항상
    정규 UUID 문자열이므로 안전하다 (port가 str을 받아도 무해).
    """

    def __init__(self, engine: Engine, algorithm_id: str) -> None:
        self.engine = engine
        self._algorithm_id = algorithm_id

    # ------------------------------------------------------------------ #
    # ControllerStateRepository port                                       #
    # ------------------------------------------------------------------ #

    def save(self, store_id: str, state: ControllerState) -> None:
        """state를 직렬화하여 새 행 INSERT (append-only, UPDATE 없음)."""
        d = state_to_dict(state)
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO controller_state_snapshots
                        (id, store_id, algorithm_id, schema_version, phase, state, created_at)
                    VALUES (
                        gen_random_uuid(),
                        cast(:store_id as uuid),
                        :algorithm_id,
                        :schema_version,
                        :phase,
                        cast(:state as jsonb),
                        now()
                    )
                    """
                ),
                {
                    "store_id": str(store_id),
                    "algorithm_id": self._algorithm_id,
                    "schema_version": d["schema_version"],
                    "phase": d["phase"],
                    "state": json.dumps(d),
                },
            )

    def load(self, store_id: str) -> Optional[ControllerState]:
        """가장 최신 스냅샷을 반환. 없으면 None."""
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT state
                    FROM controller_state_snapshots
                    WHERE store_id = cast(:store_id as uuid)
                      AND algorithm_id = :algorithm_id
                    ORDER BY created_at DESC
                    LIMIT 1
                    """
                ),
                {
                    "store_id": str(store_id),
                    "algorithm_id": self._algorithm_id,
                },
            ).mappings().first()

        if row is None:
            return None

        # psycopg3는 JSONB를 dict로 반환하지만, 혹시 str로 오면 안전하게 파싱
        raw = row["state"]
        d = raw if isinstance(raw, dict) else json.loads(raw)
        return state_from_dict(d)
