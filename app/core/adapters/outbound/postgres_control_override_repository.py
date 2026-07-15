"""Postgres 구현체 — ControlOverrideRepository 포트.

control_overrides 테이블에 대한 CRUD + 축 유니크 불변식 유지.

repo 경계 안전강하:
- list_* 조회 시 각 row를 ControlOverride.model_validate()로 파싱.
  ValidationError 발생 시 해당 row 스킵 + 에러 로그 (깨진 row → 전체 조회 실패 금지).
"""
from __future__ import annotations

import json
import logging
from collections import defaultdict
from datetime import datetime, timedelta, timezone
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

    def mark_done(self, override_id: str) -> Optional[ControlOverride]:
        """단건을 status='done'으로 전이 (졸업 등 정상 완료). 없으면 None."""
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    f"""
                    UPDATE control_overrides
                    SET status = 'done'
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

    def transition_due_overrides(
        self,
        store_id: str,
        now: datetime,
    ) -> tuple[list[ControlOverride], list[ControlOverride]]:
        """tick마다 만기 상태전이를 단일 트랜잭션에서 실행.

        TODO(제어 재작성): 축(axis) 기준으로 고칠 것 — 지금은 kind별로 done 처리한다.
          A축은 kind가 2개(off/on)인데 `WHERE kind = :kind` 로만 기존 active를 done 처리하므로,
          "예약 on + 강제 off" 시나리오에서 A축에 off·on이 동시에 active가 될 수 있다
          → uq_control_overrides_store_axis_active 위반 → IntegrityError(500).
          현재는 이 함수의 호출자가 0이라(제어 루프 삭제, PR#53) 발화하지 않지만,
          재작성이 예약 발화를 되살리는 순간 부활한다.
          수정: `WHERE kind = :kind` → `WHERE kind = ANY(:axis_kinds)`, `by_kind` → `by_axis`.
          ⚠️ 예약 오버라이드(status='scheduled')는 지금 아무도 전이시키지 않는다 = 기능 공백.
          상세: Obsidian 정리기간-리팩토링/작업문서/오버라이드-축-정합-작업문서.md

        전이 정책 (§08 §3 준수):
        1. store row FOR UPDATE — 동시 tick 직렬화 (P1-4)
        2. scheduled & effective_from <= now 로드
           a. effective_from + 30분 < now → cancelled (놓친 예약 유예, P1-5)
           b. 같은 축(kind) overdue 여러 개 → effective_from 최신 1개만 active, 나머지 cancelled (P1-5)
           c. 같은 축 이미 active → 기존 active done → 새것 active (축 유니크 보존, P1-5)
        3. active & effective_until IS NOT NULL & effective_until <= now → done (만료)
        4. 전이 후 active 목록 반환
        """
        _GRACE = timedelta(minutes=30)

        with self.engine.begin() as conn:
            # (P1-4) store row 잠금 — 동시 요청 직렬화
            conn.execute(
                text("SELECT id FROM stores WHERE id = cast(:store_id as uuid) FOR UPDATE"),
                {"store_id": store_id},
            )

            # 만기된 scheduled 전체 로드
            due_rows = conn.execute(
                text(
                    f"""
                    SELECT {_SELECT_COLS}
                    FROM control_overrides
                    WHERE store_id = cast(:store_id as uuid)
                      AND status = 'scheduled'
                      AND effective_from <= :now
                    ORDER BY effective_from
                    """
                ),
                {"store_id": store_id, "now": now},
            ).mappings().all()

            # P1-5a: 30분 유예 초과 → cancelled (놓친 예약)
            # P1-5b: 같은 축 여러 개 overdue → 최신 1개만 활성 후보, 나머지 cancelled
            stale_ids: list[str] = []
            by_kind: dict[str, list] = defaultdict(list)
            for row in due_rows:
                ov = _row_to_override(dict(row))
                if ov is None:
                    continue
                if ov.effective_from + _GRACE < now:
                    stale_ids.append(ov.id)
                else:
                    by_kind[ov.kind].append(ov)

            for stale_id in stale_ids:
                conn.execute(
                    text(
                        "UPDATE control_overrides SET status = 'cancelled' "
                        "WHERE id = cast(:id as uuid)"
                    ),
                    {"id": stale_id},
                )

            newly_activated: list[ControlOverride] = []
            for kind, ovs in by_kind.items():
                # effective_from 내림차순 정렬 → 첫 번째가 최신
                ovs_sorted = sorted(ovs, key=lambda o: o.effective_from, reverse=True)
                # 최신 제외 나머지 → cancelled
                for ov in ovs_sorted[1:]:
                    conn.execute(
                        text(
                            "UPDATE control_overrides SET status = 'cancelled' "
                            "WHERE id = cast(:id as uuid)"
                        ),
                        {"id": ov.id},
                    )
                # P1-5c: 같은 축 기존 active → done (축 유니크 보존)
                conn.execute(
                    text(
                        """
                        UPDATE control_overrides
                        SET status = 'done'
                        WHERE store_id = cast(:store_id as uuid)
                          AND kind = :kind
                          AND status = 'active'
                        """
                    ),
                    {"store_id": store_id, "kind": kind},
                )
                # 최신 scheduled → active
                to_activate = ovs_sorted[0]
                new_row = conn.execute(
                    text(
                        f"""
                        UPDATE control_overrides
                        SET status = 'active'
                        WHERE id = cast(:id as uuid)
                        RETURNING {_SELECT_COLS}
                        """
                    ),
                    {"id": to_activate.id},
                ).mappings().first()
                if new_row is not None:
                    activated_ov = _row_to_override(dict(new_row))
                    if activated_ov is not None:
                        newly_activated.append(activated_ov)

            # 만료: active & effective_until <= now → done
            conn.execute(
                text(
                    """
                    UPDATE control_overrides
                    SET status = 'done'
                    WHERE store_id = cast(:store_id as uuid)
                      AND status = 'active'
                      AND effective_until IS NOT NULL
                      AND effective_until <= :now
                    """
                ),
                {"store_id": store_id, "now": now},
            )

            # 전이 후 active 전체 조회 (단일 트랜잭션 내)
            active_rows = conn.execute(
                text(
                    f"""
                    SELECT {_SELECT_COLS}
                    FROM control_overrides
                    WHERE store_id = cast(:store_id as uuid)
                      AND status = 'active'
                    ORDER BY effective_from
                    """
                ),
                {"store_id": store_id},
            ).mappings().all()

        effective_active = [
            o for o in (_row_to_override(dict(r)) for r in active_rows)
            if o is not None
        ]
        return effective_active, newly_activated
