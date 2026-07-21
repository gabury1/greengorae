# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Outbound(driven)   [폴더: adapters/outbound/persistence]
# 왜 이 레이어인가: ControlOverrideRepository '포트'를 SQLAlchemy Engine + 생 SQL로
#   '구현'하는 driven 어댑터다. control_overrides 테이블 CRUD, 축 유니크 불변식 유지,
#   만기 상태전이 트랜잭션 등 실제 Postgres I/O가 여기서 일어난다(안→바깥으로 나가는 문).
#   비즈니스 규칙을 새로 만들지 않고, 포트 계약을 인프라 기술로 번역할 뿐이다.
# 의존 규칙: 어댑터는 안쪽(ports·domain)을 향해서만 의존. 포트를 상속해 구현하고
#   도메인 모델을 재료로 쓴다. application/inbound 어댑터를 역참조하면 안 된다.
# 경계 점검: ✅ import는 domain(models.schedule.ControlOverride) + ports
#   (control_override_repository.ControlOverrideRepository) + 인프라(sqlalchemy·uuid6·json).
#   포트를 상속(class ...(ControlOverrideRepository))하고 application/inbound은 전혀
#   참조하지 않는다 — 화살표가 바깥→안으로 올바르게 향한다.
# ═══════════════════════════════════════════════════════
"""Postgres 구현체 — ControlOverrideRepository 포트.

control_overrides 테이블에 대한 CRUD + 축 유니크 불변식 유지.

핵심 책임:
- 오버라이드 조회/생성/취소/완료·만기 상태전이를 생 SQL로 수행.
- store row FOR UPDATE 잠금으로 동시 tick/요청을 직렬화(축 유니크 보완).
- DB row → 도메인 모델(ControlOverride) 경계 안전강하.

주요 협력자:
- 포트: app.core.ports.control_override_repository.ControlOverrideRepository (구현 대상).
- 도메인: app.core.domain.models.schedule.ControlOverride (조회 결과·입력 재료).
- 외부: SQLAlchemy Engine(Postgres), uuid6.uuid7(정렬가능 PK).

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
        # payload는 드라이버에 따라 dict(jsonb 자동파싱) 또는 str로 온다 → str이면 수동 파싱.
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
        # WHY: 깨진 row 하나가 list_* 조회 전체를 실패시키지 않게 스킵 + 로그(경계 안전강하).
        _logger.error(
            "ControlOverride.model_validate 실패 — row 스킵. id=%s err=%s",
            row.get("id"),
            exc,
        )
        return None


# 모든 SELECT/RETURNING이 공유하는 컬럼 목록. uuid는 ::text 캐스팅해 파이썬 str로 받는다.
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
            row = (
                conn.execute(
                    text(
                        f"""
                    SELECT {_SELECT_COLS}
                    FROM control_overrides
                    WHERE id = cast(:override_id as uuid)
                    """
                    ),
                    {"override_id": override_id},
                )
                .mappings()
                .first()
            )

        if row is None:
            return None
        return _row_to_override(dict(row))

    def list_by_store_and_statuses(
        self,
        store_id: str,
        statuses: list[str],
    ) -> list[ControlOverride]:
        # statuses 비면 상태필터 없이 store 전체 — ANY(빈 배열)로 0건 되는 함정을 분기로 회피.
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
        # kinds 비면 매칭 대상 없음 → DB 왕복 없이 즉시 빈 목록.
        if not kinds:
            return []
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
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
                )
                .mappings()
                .all()
            )

        result = []
        for row in rows:
            override = _row_to_override(dict(row))
            if override is not None:
                result.append(override)
        return result

    def cancel(self, override_id: str) -> Optional[ControlOverride]:
        with self.engine.begin() as conn:
            row = (
                conn.execute(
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
                )
                .mappings()
                .first()
            )

        # 이미 종료(done/cancelled)면 WHERE 불일치로 0행 → None (멱등: 재취소 무해).
        if row is None:
            return None
        return _row_to_override(dict(row))

    def mark_done(self, override_id: str) -> Optional[ControlOverride]:
        """단건을 status='done'으로 전이 (졸업 등 정상 완료). 없으면 None."""
        with self.engine.begin() as conn:
            row = (
                conn.execute(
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
                )
                .mappings()
                .first()
            )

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

        # 발효시각이 이미 지났으면 곧장 active, 미래면 scheduled로 넣는다(예약).
        initial_status = "active" if override.effective_from <= now_utc else "scheduled"

        payload_json = json.dumps(override.payload) if override.payload is not None else None

        # begin() = 단일 트랜잭션. (0)~(2)를 원자적으로 묶어 축 유니크 불변식이 깨질 창을 없앤다.
        with self.engine.begin() as conn:
            # (0) store 행 잠금 — 동시 요청 직렬화 (partial unique index 보완)
            conn.execute(
                text("SELECT id FROM stores WHERE id = cast(:store_id as uuid) FOR UPDATE"),
                {"store_id": override.store_id},
            )

            # (1) 축 active 취소 — 새 오버라이드가 점유할 축의 기존 active를 먼저 비워
            #     uq_control_overrides_store_axis_active 위반을 예방.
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

            # (2) INSERT (+ (3) 즉시 status 반영). PK는 uuid7 — 시간순 정렬성 확보.
            row = (
                conn.execute(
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
                )
                .mappings()
                .first()
            )

        # RETURNING이 있는 INSERT는 정상시 반드시 1행 → None이면 계약 위반이므로 즉시 예외.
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
        _GRACE = timedelta(minutes=30)  # 놓친 예약 유예 한계: 발효 후 30분 넘게 지나면 취소.

        # 전체 전이를 하나의 트랜잭션으로 — 중간 상태(축 중복 등)가 다른 tick에 노출되지 않게.
        with self.engine.begin() as conn:
            # (P1-4) store row 잠금 — 동시 요청 직렬화
            conn.execute(
                text("SELECT id FROM stores WHERE id = cast(:store_id as uuid) FOR UPDATE"),
                {"store_id": store_id},
            )

            # 만기된 scheduled 전체 로드
            due_rows = (
                conn.execute(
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
                )
                .mappings()
                .all()
            )

            # P1-5a: 30분 유예 초과 → cancelled (놓친 예약)
            # P1-5b: 같은 축 여러 개 overdue → 최신 1개만 활성 후보, 나머지 cancelled
            stale_ids: list[str] = []
            by_kind: dict[str, list] = defaultdict(list)
            for row in due_rows:
                ov = _row_to_override(dict(row))
                if ov is None:
                    continue
                # 유예 초과분은 활성화 후보에서 빼고 취소 목록으로 격리.
                if ov.effective_from + _GRACE < now:
                    stale_ids.append(ov.id)
                else:
                    by_kind[ov.kind].append(ov)

            for stale_id in stale_ids:
                conn.execute(
                    text("UPDATE control_overrides SET status = 'cancelled' WHERE id = cast(:id as uuid)"),
                    {"id": stale_id},
                )

            newly_activated: list[ControlOverride] = []
            for kind, ovs in by_kind.items():
                # effective_from 내림차순 정렬 → 첫 번째가 최신
                ovs_sorted = sorted(ovs, key=lambda o: o.effective_from, reverse=True)
                # 최신 제외 나머지 → cancelled (한 축엔 하나만 active 가능하므로 중복 후보 정리)
                for ov in ovs_sorted[1:]:
                    conn.execute(
                        text(
                            "UPDATE control_overrides SET status = 'cancelled' WHERE id = cast(:id as uuid)"
                        ),
                        {"id": ov.id},
                    )
                # P1-5c: 같은 축 기존 active → done (축 유니크 보존)
                #        새것을 active로 올리기 전에 기존 active를 비워야 유니크 인덱스 위반을 피함.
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
                new_row = (
                    conn.execute(
                        text(
                            f"""
                        UPDATE control_overrides
                        SET status = 'active'
                        WHERE id = cast(:id as uuid)
                        RETURNING {_SELECT_COLS}
                        """
                        ),
                        {"id": to_activate.id},
                    )
                    .mappings()
                    .first()
                )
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

            # 전이 후 active 전체 조회 (단일 트랜잭션 내) — 커밋 전 확정 스냅샷을 반환.
            active_rows = (
                conn.execute(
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
                )
                .mappings()
                .all()
            )

        effective_active = [o for o in (_row_to_override(dict(r)) for r in active_rows) if o is not None]
        return effective_active, newly_activated
