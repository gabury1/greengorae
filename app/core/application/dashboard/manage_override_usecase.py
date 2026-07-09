"""ManageOverrideUsecase — POST/DELETE /dashboard/stores/{store_id}/control/overrides.

불변식:
- active 축별 유니크: A축(off/on), B축(setpoint). 생성 시 같은 축 active를 트랜잭션 내 취소.
- probe: off 활성 중 → 409.
- setpoint: controller phase=PROBING → 409 (probe 트랙은 A/B 오버라이드 무시 — 성공처럼 보이면 안 됨).
- setpoint: effective_from 시점 영업 외(occupied=False) → 422 (영업 안 하는데 온도 조정 무의미).
- setpoint effective_until: 서버가 당일 영업종료(또는 KST 자정)으로 계산 — 도메인 compute_setpoint_until 위임.
- off effective_until: FE 제공값 유지(일시정지 허용). 생략 시 None(무기한 킬 스위치).
- probe effective_until: 항상 None(무기한 — 졸업/취소까지).
- effective_from 생략 → now() 주입.
- effective_from <= now → INSERT 후 즉시 status='active'.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from greengorae_control.domain.types import ControllerPhase

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.inbound.dto.dashboard_request import CreateOverrideRequest
from app.core.domain.models.schedule import ControlOverride
from app.core.domain.services.store_schedule import (
    compute_setpoint_until,
    resolve_schedule_state,
)
from app.core.ports.control_override_repository import ControlOverrideRepository
from app.core.ports.controller_state_repository import ControllerStateRepository
from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)

# 축 정의
_AXIS_A = ["off", "on"]
_AXIS_B = ["setpoint"]


class ManageOverrideUsecase:
    def __init__(
        self,
        override_repo: ControlOverrideRepository,
        sensor_repo: SensorRepository,
        state_repo: ControllerStateRepository,
    ) -> None:
        self.override_repo = override_repo
        self.sensor_repo = sensor_repo
        self.state_repo = state_repo

    def create(
        self,
        store_id: str,
        req: CreateOverrideRequest,
    ) -> ControlOverride:
        now_utc = datetime.now(timezone.utc)
        effective_from = req.effective_from or now_utc

        # tz-aware 보장
        if effective_from.tzinfo is None:
            effective_from = effective_from.replace(tzinfo=timezone.utc)

        # off 활성 중 probe → 409
        if req.kind == "probe":
            off_actives = self.override_repo.list_active_by_kinds(store_id, ["off"])
            if off_actives:
                raise AppException(DashboardErrorCode.OVERRIDE_CONFLICT)

        # effective_until 결정
        effective_until = req.effective_until
        if req.kind == "setpoint":
            # [가드] PROBING 진행 중 → 409
            # (probe 트랙은 A/B 오버라이드를 무시하므로 어차피 안 먹음 — 성공처럼 보이면 안 됨)
            state = self.state_repo.load(store_id)
            if state is not None and state.phase == ControllerPhase.PROBING:
                raise AppException(DashboardErrorCode.OVERRIDE_PROBING_IN_PROGRESS)

            schedule = self.sensor_repo.get_store_schedule(store_id)
            if schedule is None:
                raise AppException(DashboardErrorCode.STORE_NOT_FOUND)

            # [가드] effective_from 시점 영업 외(occupied=False) → 422
            # (B9 게이트로 무해화는 되지만 사장님께 성공처럼 보이는 걸 차단.
            #  on 오버라이드 활성 중이면 occupied=True → 허용)
            active_overrides = self.override_repo.list_by_store_and_statuses(
                store_id, ["active"]
            )
            resolved = resolve_schedule_state(schedule, active_overrides, effective_from)
            if not resolved.occupied:
                raise AppException(DashboardErrorCode.OVERRIDE_OUTSIDE_BUSINESS_HOURS)

            # 서버가 당일 영업종료 시각 계산 (FE 값 무시) — 도메인 서비스 위임
            effective_until = compute_setpoint_until(schedule, effective_from)
        elif req.kind == "probe":
            effective_until = None  # probe: 무기한 (졸업/취소까지)
        else:
            # kind='off' or 'on': FE 제공 effective_until 그대로 사용
            # off: None=무기한(킬 스위치), 지정=일시정지
            # on: 이벤트 종료 시각 또는 None=무기한
            if effective_until is not None and effective_until.tzinfo is None:
                effective_until = effective_until.replace(tzinfo=timezone.utc)

        # 축 결정
        if req.kind in _AXIS_A:
            axis_kinds = _AXIS_A
        elif req.kind in _AXIS_B:
            axis_kinds = _AXIS_B
        else:
            axis_kinds = []  # probe

        # 도메인 모델 임시 생성 (id는 repo가 uuid7로 발급)
        override = ControlOverride(
            id="00000000-0000-0000-0000-000000000000",  # repo가 교체
            store_id=store_id,
            kind=req.kind,
            payload=req.payload,
            effective_from=effective_from,
            effective_until=effective_until,
            status="scheduled",
        )

        created = self.override_repo.create_cancelling_axis(override, axis_kinds)
        logger.info(
            "오버라이드 생성",
            extra={"_obs": {
                "event": "override_created",
                "log_group": "audit",
                "payload": {
                    "store_id": str(created.store_id),
                    "override_id": str(created.id),
                    "kind": created.kind,
                    "status": created.status,
                },
            }},
        )
        return created

    def list_overrides(
        self,
        store_id: str,
        statuses: list[str],
    ) -> list[ControlOverride]:
        """오버라이드 목록 조회. statuses=[] → 전체."""
        return self.override_repo.list_by_store_and_statuses(store_id, statuses)

    def cancel(self, store_id: str, override_id: str) -> ControlOverride:
        """오버라이드를 status='cancelled'로 전이."""
        existing = self.override_repo.get_by_id(override_id)
        if existing is None:
            raise AppException(DashboardErrorCode.OVERRIDE_NOT_FOUND)
        if existing.store_id != store_id:
            raise AppException(DashboardErrorCode.OVERRIDE_NOT_FOUND)
        if existing.status in ("done", "cancelled"):
            raise AppException(DashboardErrorCode.OVERRIDE_ALREADY_TERMINAL)

        result = self.override_repo.cancel(override_id)
        if result is None:
            raise AppException(DashboardErrorCode.OVERRIDE_NOT_FOUND)
        logger.info(
            "오버라이드 취소",
            extra={"_obs": {
                "event": "override_cancelled",
                "log_group": "audit",
                "payload": {
                    "store_id": str(result.store_id),
                    "override_id": str(result.id),
                    "kind": result.kind,
                    "status": result.status,
                },
            }},
        )
        return result
