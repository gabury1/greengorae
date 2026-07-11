"""규칙 기반 자동제어 v1 — 한 사이클 orchestration.

스펙: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
기존 decide()/probe/W행렬 경로를 대체한다. 판정은 전부 순수 함수
(control_phase / zone_rule_control / kitchen_rule_control / pre_open_rule)에
위임하고, 이 클래스는 로드→판정→발행→저장의 경계만 소유한다.

우선순위(§2): flag/shadow > off > on(effective phase) > setpoint >
stale fail-safe > phase 명령 > FSM > 30분 재단언.

발행 계약:
- 같은 desired는 재발행하지 않는다. 단 non-OFF desired가 마지막 publish 성공 후
  1,800초 이상 유지되면 1회 재단언한다(단방향 IR 보상, §7).
- publish 성공은 MQTT 발행까지만 의미한다 — 허브 ACK·에어컨 수신은 미보장(정직한 계약).
  실제 ACK 루프는 v2. 유실 보상은 재단언 + canary 온도반응 관찰.
- 발행 실패 존은 상태를 갱신하지 않는다 → 다음 틱 재시도.
- shadow 모드는 실제 발행·DB 저장 없이 in-memory 상태로 판정·재단언을 시뮬레이션한다.
"""
import logging
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Optional

from app.core.domain.models.control import ControlPolicy
from app.core.domain.models.rule_control import (
    DesiredCommand,
    KitchenControlState,
    StorePhase,
    StoreRuleControlState,
    ZoneControlState,
    ZoneFsmMode,
    ZoneObservation,
)
from app.core.domain.models.schedule import ControlOverride, StoreSchedule
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.command_service import CommandService
from app.core.domain.services.control_phase import resolve_store_phase
from app.core.domain.services.hub_service import HubService
from app.core.domain.services.kitchen_rule_control import (
    KitchenRuleConfig,
    step_kitchen_closed,
)
from app.core.domain.services.pre_open_rule import step_zone_pre_open
from app.core.domain.services.zone_rule_control import (
    ZoneRuleConfig,
    step_zone_open,
)
from app.core.ports.models import Command
from app.core.ports.rule_control_repository import (
    RuleControlStateRepository,
    StorePolicyRepository,
    ZoneReadingRepository,
)

logger = logging.getLogger(__name__)

REASSERT_SECONDS = 1800  # §7 — non-OFF desired 재단언 주기

_OFF = DesiredCommand(power=False)
_PRE_CLOSE_FAN = DesiredCommand(power=True, mode="FAN", fan="AUTO")


@dataclass(frozen=True)
class RuleControlCycleResult:
    status: str  # OK / SHADOW / OFF_GATE / NOT_CONFIGURED / SKIPPED_NO_AIRCONS
    phase: Optional[StorePhase] = None
    aircon_count: int = 0
    commands_sent: int = 0


@dataclass(frozen=True)
class _StoreRuleParams:
    zone: ZoneRuleConfig
    kitchen: KitchenRuleConfig
    min_command_interval_seconds: int
    pre_close_fan_enabled: bool
    kitchen_sensor_node_id: Optional[str]


def _build_params(policy: ControlPolicy) -> Optional[_StoreRuleParams]:
    """policy → 규칙 파라미터. 검증 실패면 None (가짜 기본값 운전 금지, §2).

    상호검증 (codex 검증 P1-11):
    - 16≤L<M<H≤30 그리고 IR 정수화(round) 후에도 L<M<H 유지
      (round(22.4)==22라 float 순서만 보면 HOLD와 BOOST가 같은 IR 온도가 될 수 있음)
    - deadband 0.3~2.0°C, min_command_interval 300~3600초
    - 주방: 16≤target≤stop<trigger≤35, vent 60~3600초
    """
    low = float(policy.min_target_temp)
    mid = float(policy.default_target_temp)
    high = float(policy.max_target_temp)
    if not (16.0 <= low < mid < high <= 30.0):
        logger.error(
            "정책 온도범위 오류 (L=%s M=%s H=%s): 16≤L<M<H≤30 위반 — 자동제어 미시작",
            low, mid, high,
        )
        return None
    if not (int(round(low)) < int(round(mid)) < int(round(high))):
        logger.error(
            "정책 온도 IR 정수화 충돌 (L=%s M=%s H=%s → %d/%d/%d) — 자동제어 미시작",
            low, mid, high, int(round(low)), int(round(mid)), int(round(high)),
        )
        return None
    deadband = float(policy.temperature_deadband_c or Decimal("0.5"))
    if not (0.3 <= deadband <= 2.0):
        logger.error("deadband 범위 오류 (%s): 0.3~2.0 — 자동제어 미시작", deadband)
        return None
    min_interval = int(policy.min_command_interval_seconds or 300)
    if not (300 <= min_interval <= 3600):
        logger.error("min_command_interval 범위 오류 (%s): 300~3600 — 자동제어 미시작", min_interval)
        return None

    rule_params = {}
    if isinstance(policy.parameters, dict):
        candidate = policy.parameters.get("rule_control")
        if isinstance(candidate, dict):
            rule_params = candidate
    kitchen_target = float(rule_params.get("kitchen_target_c", 22.0))
    kitchen_stop = float(rule_params.get("kitchen_stop_c", 25.0))
    kitchen_trigger = float(rule_params.get("kitchen_trigger_c", 28.0))
    kitchen_vent = int(rule_params.get("kitchen_vent_seconds", 1800))
    if not (16.0 <= kitchen_target <= kitchen_stop < kitchen_trigger <= 35.0):
        logger.error(
            "주방 임계 순서 오류 (target=%s stop=%s trigger=%s) — 자동제어 미시작",
            kitchen_target, kitchen_stop, kitchen_trigger,
        )
        return None
    if not (60 <= kitchen_vent <= 3600):
        logger.error("주방 vent 시간 범위 오류 (%s): 60~3600초 — 자동제어 미시작", kitchen_vent)
        return None

    return _StoreRuleParams(
        zone=ZoneRuleConfig(
            low_c=low,
            mid_c=mid,
            high_c=high,
            deadband_c=deadband,
        ),
        kitchen=KitchenRuleConfig(
            trigger_c=kitchen_trigger,
            stop_c=kitchen_stop,
            target_c=kitchen_target,
            vent_seconds=kitchen_vent,
            high_c=high,
        ),
        min_command_interval_seconds=min_interval,
        pre_close_fan_enabled=bool(rule_params.get("pre_close_fan_enabled", True)),
        kitchen_sensor_node_id=(
            str(rule_params["kitchen_sensor_node_id"])
            if rule_params.get("kitchen_sensor_node_id")
            else None
        ),
    )


class RuleAutoControlUsecase:
    def __init__(
        self,
        aircon_service: AirconService,
        hub_service: HubService,
        command_service: CommandService,
        store_repo,  # SensorRepository — get_store_schedule
        override_repo,  # ControlOverrideRepository — transition_due_overrides
        state_repo: RuleControlStateRepository,
        reading_repo: ZoneReadingRepository,
        policy_repo: StorePolicyRepository,
        shadow: bool = False,
    ):
        self._aircon_service = aircon_service
        self._hub_service = hub_service
        self._command_service = command_service
        self._store_repo = store_repo
        self._override_repo = override_repo
        self._state_repo = state_repo
        self._reading_repo = reading_repo
        self._policy_repo = policy_repo
        self._shadow = shadow
        # shadow 모드 전용 in-memory 상태 — 실제 rule_control_state를 오염시키지 않으면서
        # 3~7일 shadow 동안 FSM 연속성(전이·재단언·타이머)을 검증 가능하게 한다 (P0-9).
        # 프로세스 재기동 시 리셋되는 것은 의도된 동작(콜드스타트 로그도 검증 대상).
        self._shadow_states: dict[str, StoreRuleControlState] = {}

    # ── 사이클 ───────────────────────────────────────────────────────────────

    async def run_cycle(self, store_id: str, *, now: datetime) -> RuleControlCycleResult:
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")

        awns = self._aircon_service.list_by_store(store_id)
        if not awns:
            return RuleControlCycleResult(status="SKIPPED_NO_AIRCONS")
        awns = sorted(awns, key=lambda a: str(a.aircon.id))

        # 전제조건 (§2, codex 검증 P0-6): 페어링 안 된 에어컨이 하나라도 있으면 미시작.
        # 일부 존만 제어하면 사장은 전 존 자동제어를 기대하는데 조용히 빠진 존이 생긴다.
        unpaired = [
            str(a.aircon.id) for a in awns
            if a.sensor_node is None or a.ir_node is None
        ]
        if unpaired:
            self._log_not_configured(
                store_id, f"센서/IR 노드 미페어링 에어컨 존재: {unpaired}"
            )
            return RuleControlCycleResult(status="NOT_CONFIGURED", aircon_count=len(awns))

        hubs_by_id = {
            str(hub.id): hub.mac_address for hub in self._hub_service.list_by_store(store_id)
        }
        effective_active, _newly = self._override_repo.transition_due_overrides(store_id, now)

        policy = self._policy_repo.get_active_store_policy(store_id)
        if policy is None:
            self._log_not_configured(store_id, "active store-level policy 없음")
            return RuleControlCycleResult(status="NOT_CONFIGURED", aircon_count=len(awns))
        params = _build_params(policy)
        if params is None:
            self._log_not_configured(store_id, "정책 온도범위 오류")
            return RuleControlCycleResult(status="NOT_CONFIGURED", aircon_count=len(awns))

        schedule = self._store_repo.get_store_schedule(store_id)
        if schedule is None or not schedule.operating.hours:
            self._log_not_configured(store_id, "영업시간(schedule.operating) 미설정")
            return RuleControlCycleResult(status="NOT_CONFIGURED", aircon_count=len(awns))

        state = self._load_state(store_id)

        # off 오버라이드 — 전부에 우선 (§2)
        if any(o.kind == "off" for o in effective_active):
            return await self._run_off_gate(store_id, awns, hubs_by_id, state, now)

        actual_phase = resolve_store_phase(schedule, now)
        on_active = any(o.kind == "on" for o in effective_active)
        effective_phase = (
            StorePhase.OPEN if (on_active and actual_phase is StorePhase.CLOSED) else actual_phase
        )
        setpoint_temp = self._active_setpoint(effective_active)
        # 오버라이드 지문 — 시작·만료를 phase 엣지처럼 즉시 반영 (codex 검증 P1-7/8)
        override_key = f"on={on_active}|sp={setpoint_temp}"

        node_ids = [
            str(a.sensor_node.id) for a in awns if a.sensor_node is not None
        ]
        # per_node=6: 센서 30초 주기 기준 최근 ~3분 창 — fresh 쌍 탐색(60~600초 간격)에 충분
        observations = self._reading_repo.get_recent_observations(node_ids, per_node=6)

        sent = 0
        new_zones: dict[str, ZoneControlState] = dict(state.zones)
        # OPEN 복귀 시 주방 FSM 리셋 — 지난밤 VENTING 타이머·COOLING이 다음 CLOSED로
        # 새어들어 현재 존 desired와 충돌하는 것 방지 (codex 검증 P1-10)
        new_kitchen: KitchenControlState = (
            state.kitchen if effective_phase is StorePhase.CLOSED else KitchenControlState()
        )
        phase_changed = state.phase != effective_phase
        edge = phase_changed or override_key != state.override_key

        for awn in awns:
            aircon_id = str(awn.aircon.id)
            old_zone = state.zones.get(aircon_id, ZoneControlState())
            obs = (
                observations.get(str(awn.sensor_node.id), [])
                if awn.sensor_node is not None
                else []
            )

            is_kitchen = (
                effective_phase is StorePhase.CLOSED
                and params.kitchen_sensor_node_id is not None
                and awn.sensor_node is not None
                and str(awn.sensor_node.id) == params.kitchen_sensor_node_id
            )

            if is_kitchen:
                # CLOSED 진입 엣지·콜드스타트: 주방 존도 기준 OFF 먼저 확립 (스펙 §3·§5,
                # codex 검증 P0-2/3 — 영업 중 COOL이 마감 후 무기한 유지되던 버그).
                # FSM은 다음 틱부터 관측 기반으로 시작한다.
                if phase_changed or old_zone.desired is None:
                    new_zone = old_zone.model_copy(
                        update={
                            "desired": _OFF,
                            "fsm": ZoneFsmMode.HOLD,
                            "pre_open_relaxed": False,
                            "stale_halted": False,
                        }
                    )
                    ok, did_send = await self._sync_zone(
                        store_id, awn, hubs_by_id, old_zone, new_zone, now,
                        allow_reassert=False,
                    )
                    if ok:
                        new_kitchen = KitchenControlState()
                        new_zones[aircon_id] = self._stamp_publish(new_zone, old_zone, now, did_send)
                        sent += 1 if did_send else 0
                    continue

                stepped_kitchen, kitchen_cmd = step_kitchen_closed(
                    state.kitchen, obs, now, params.kitchen, params.zone
                )
                new_zone = old_zone.model_copy(
                    update={"desired": kitchen_cmd or old_zone.desired}
                )
                reassert_ok = (
                    stepped_kitchen.phase.value == "COOLING"
                    and not stepped_kitchen.stale_halted
                )
                ok, did_send = await self._sync_zone(
                    store_id, awn, hubs_by_id, old_zone, new_zone, now,
                    allow_reassert=reassert_ok,
                )
                if ok:
                    new_kitchen = stepped_kitchen
                    new_zones[aircon_id] = self._stamp_publish(new_zone, old_zone, now, did_send)
                    sent += 1 if did_send else 0
                continue

            new_zone = self._step_general_zone(
                effective_phase, old_zone, obs, now, params, setpoint_temp
            )
            # min_command_interval — 일반 FSM 전환에만.
            # phase 엣지·오버라이드 시작/만료(edge)·stale 전환은 우회 (§4, P1-7/8)
            if (
                effective_phase is StorePhase.OPEN
                and setpoint_temp is None
                and not edge
                and not old_zone.stale_halted
                and not new_zone.stale_halted
                and old_zone.desired is not None
                and new_zone.desired != old_zone.desired
                and old_zone.last_publish_at is not None
                and (now - old_zone.last_publish_at).total_seconds()
                < params.min_command_interval_seconds
            ):
                new_zone = old_zone  # 전환 억제 (명령·상태 모두 유지)

            allow_reassert = (
                new_zone.desired is not None
                and new_zone.desired.power
                and not new_zone.stale_halted
                # PRE_CLOSE FAN은 종료 시각이 정해진 명령이라 재단언 제외 (§7).
                # 단 setpoint 오버라이드 COOL은 PRE_CLOSE에서도 재단언 대상 (P1-12).
                and not (
                    effective_phase is StorePhase.PRE_CLOSE and setpoint_temp is None
                )
            )
            ok, did_send = await self._sync_zone(
                store_id, awn, hubs_by_id, old_zone, new_zone, now,
                allow_reassert=allow_reassert,
            )
            if ok:
                new_zones[aircon_id] = self._stamp_publish(new_zone, old_zone, now, did_send)
                sent += 1 if did_send else 0

        self._save_state(
            store_id,
            StoreRuleControlState(
                phase=effective_phase,
                zones=new_zones,
                kitchen=new_kitchen,
                override_key=override_key,
            ),
        )
        self._save_last_occupied(store_id, effective_phase is not StorePhase.CLOSED)

        status = "SHADOW" if self._shadow else "OK"
        logger.info(
            "🧭 rule cycle store=%s phase=%s sent=%d/%d%s",
            store_id, effective_phase.value, sent, len(awns),
            " (shadow)" if self._shadow else "",
            extra={"_obs": {
                "event": "rule_control_cycle",
                "log_group": "control",
                "payload": {
                    "store_id": store_id,
                    "phase": effective_phase.value,
                    "shadow": self._shadow,
                    "aircon_count": len(awns),
                    "commands_sent": sent,
                },
            }},
        )
        return RuleControlCycleResult(
            status=status,
            phase=effective_phase,
            aircon_count=len(awns),
            commands_sent=sent,
        )

    # ── phase별 일반 존 판정 ─────────────────────────────────────────────────

    def _step_general_zone(
        self,
        phase: StorePhase,
        old_zone: ZoneControlState,
        obs: list[ZoneObservation],
        now: datetime,
        params: _StoreRuleParams,
        setpoint_temp: Optional[float],
    ) -> ZoneControlState:
        if phase is StorePhase.CLOSED:
            # 진입 시 OFF, 존 상태 리셋 (다음 영업일 새 출발)
            return old_zone.model_copy(
                update={
                    "desired": _OFF,
                    "fsm": ZoneFsmMode.HOLD,
                    "pre_open_relaxed": False,
                    "stale_halted": False,
                }
            )

        if setpoint_temp is not None:
            # setpoint 오버라이드: FSM·RH gate·PRE_CLOSE FAN 무시 (§8)
            fixed = DesiredCommand(
                power=True, mode="COOL",
                temp=max(16, min(30, int(round(setpoint_temp)))), fan="AUTO",
            )
            return old_zone.model_copy(update={"desired": fixed, "stale_halted": False})

        if phase is StorePhase.PRE_OPEN:
            return step_zone_pre_open(old_zone, obs, now, params.zone)

        if phase is StorePhase.PRE_CLOSE:
            if params.pre_close_fan_enabled:
                return old_zone.model_copy(
                    update={"desired": _PRE_CLOSE_FAN, "stale_halted": False}
                )
            return step_zone_open(old_zone, obs, now, params.zone)

        # OPEN
        return step_zone_open(old_zone, obs, now, params.zone)

    # ── off 게이트 ───────────────────────────────────────────────────────────

    async def _run_off_gate(
        self, store_id, awns, hubs_by_id, state: StoreRuleControlState, now: datetime
    ) -> RuleControlCycleResult:
        sent = 0
        new_zones: dict[str, ZoneControlState] = dict(state.zones)
        for awn in awns:
            aircon_id = str(awn.aircon.id)
            old_zone = state.zones.get(aircon_id, ZoneControlState())
            new_zone = old_zone.model_copy(
                update={
                    "desired": _OFF,
                    "fsm": ZoneFsmMode.HOLD,
                    "pre_open_relaxed": False,
                    "stale_halted": False,
                }
            )
            ok, did_send = await self._sync_zone(
                store_id, awn, hubs_by_id, old_zone, new_zone, now, allow_reassert=False
            )
            if ok:
                new_zones[aircon_id] = self._stamp_publish(new_zone, old_zone, now, did_send)
                sent += 1 if did_send else 0
        self._save_state(
            store_id,
            StoreRuleControlState(
                phase=state.phase,
                zones=new_zones,
                kitchen=KitchenControlState(),  # off는 주방 감시도 정지 — 상태 리셋
                override_key="off",
            ),
        )
        self._save_last_occupied(store_id, False)
        return RuleControlCycleResult(
            status="SHADOW" if self._shadow else "OFF_GATE",
            phase=state.phase,
            aircon_count=len(awns),
            commands_sent=sent,
        )

    # ── 상태 저장 (shadow 분리) ──────────────────────────────────────────────

    def _load_state(self, store_id: str) -> StoreRuleControlState:
        """shadow는 in-memory 상태, 실모드는 DB 상태. 서로 오염 없음 (P0-9)."""
        if self._shadow:
            return self._shadow_states.get(store_id) or StoreRuleControlState()
        return self._state_repo.load(store_id) or StoreRuleControlState()

    def _save_state(self, store_id: str, state: StoreRuleControlState) -> None:
        if self._shadow:
            self._shadow_states[store_id] = state
            return
        self._state_repo.save(store_id, state)

    def _save_last_occupied(self, store_id: str, occupied: bool) -> None:
        """stores.last_occupied 연속성 유지 (라이브 버전과 동일 의미). shadow는 DB 불변."""
        if self._shadow:
            return
        try:
            self._store_repo.save_last_occupied(store_id, occupied)
        except Exception:
            logger.warning("last_occupied 갱신 실패(무시) store=%s", store_id, exc_info=True)

    # ── 발행 ────────────────────────────────────────────────────────────────

    async def _sync_zone(
        self,
        store_id: str,
        awn,
        hubs_by_id: dict,
        old_zone: ZoneControlState,
        new_zone: ZoneControlState,
        now: datetime,
        *,
        allow_reassert: bool,
    ) -> tuple[bool, bool]:
        """desired 변화·재단언에 따라 IR 발행. (상태확정 ok, 발행함 did_send).

        ok=False면 발행 실패 — 호출처는 존 상태를 갱신하지 않는다(다음 틱 재시도).
        """
        desired = new_zone.desired
        changed = desired is not None and desired != old_zone.desired
        reassert_due = (
            allow_reassert
            and not changed
            and desired is not None
            and desired.power
            and old_zone.last_publish_at is not None
            and (now - old_zone.last_publish_at).total_seconds() >= REASSERT_SECONDS
        )
        if not changed and not reassert_due:
            return True, False

        if self._shadow:
            # 가상 publish: 발행은 생략하되 did_send=True로 publish 시각을 기록해
            # shadow에서도 30분 재단언 판단·로그가 실동작과 동일하게 진행되게 한다.
            logger.info(
                "👻 shadow: store=%s aircon=%s → %s%s (발행 생략)",
                store_id, awn.aircon.id, desired.model_dump(exclude_none=True),
                " (재단언)" if reassert_due else "",
            )
            return True, True

        ir_node = awn.ir_node
        if ir_node is None:
            logger.warning("⚠️ SKIP aircon %s: ir_node 없음", awn.aircon.id)
            return False, False
        hub_mac = hubs_by_id.get(str(ir_node.hub_id))
        if hub_mac is None:
            logger.warning("⚠️ SKIP aircon %s: hub mac 미조회", awn.aircon.id)
            return False, False

        command = Command.build_ir_command(
            target=ir_node.mac_address,
            power=desired.power,
            mode=desired.mode,
            temp=desired.temp,
            fan=desired.fan,
        )
        try:
            await self._command_service.send_command(hub_mac, [command])
        except Exception:
            logger.exception(
                "❌ 발행 실패 store=%s aircon=%s", store_id, awn.aircon.id,
                extra={"_obs": {
                    "event": "control_ir_send_failed",
                    "log_group": "control",
                    "payload": {
                        "store_id": store_id,
                        "aircon_id": str(awn.aircon.id),
                        "command_type": command.type,
                    },
                }},
            )
            return False, False

        # 대시보드·모바일 가시성 (PR #48 계약): runtime.command_logs 외에
        # device_commands(source=SYSTEM)에도 기록 — 앱 최근 이벤트가 이 테이블을 읽는다.
        # best-effort 관측용: 실패해도 제어는 계속한다.
        try:
            self._store_repo.record_rule_device_command(
                command.cmd_id, awn.aircon.id, ir_node.id, ir_node.hub_id, command.payload,
            )
        except Exception:
            logger.warning(
                "device_commands 기록 실패(관측용, 무시) store=%s aircon=%s",
                store_id, awn.aircon.id, exc_info=True,
            )
        logger.info(
            "✅ IR 발행 store=%s aircon=%s payload=%s%s",
            store_id, awn.aircon.id, command.payload,
            " (재단언)" if reassert_due else "",
            extra={"_obs": {
                "event": "control_ir_send",
                "log_group": "control",
                "payload": {
                    "store_id": store_id,
                    "aircon_id": str(awn.aircon.id),
                    "hub_id": str(ir_node.hub_id),
                    "node_id": str(ir_node.id),
                    "command_type": command.type,
                    "action": "power_on" if desired.power else "power_off",
                    "reassert": reassert_due,
                    "cmd_id": command.cmd_id,
                    "source": "rule_auto_control",
                },
            }},
        )
        return True, True

    @staticmethod
    def _stamp_publish(
        new_zone: ZoneControlState,
        old_zone: ZoneControlState,
        now: datetime,
        did_send: bool,
    ) -> ZoneControlState:
        if did_send:
            return new_zone.model_copy(update={"last_publish_at": now})
        if new_zone.last_publish_at is None and old_zone.last_publish_at is not None:
            return new_zone.model_copy(update={"last_publish_at": old_zone.last_publish_at})
        return new_zone

    @staticmethod
    def _active_setpoint(overrides: list[ControlOverride]) -> Optional[float]:
        for override in overrides:
            if override.kind == "setpoint":
                target = (override.payload or {}).get("target_temp_c")
                if target is not None:
                    return float(target)
        return None

    @staticmethod
    def _log_not_configured(store_id: str, reason: str) -> None:
        logger.warning(
            "🛑 자동제어 미시작 store=%s: %s (설정 필요)", store_id, reason,
            extra={"_obs": {
                "event": "rule_control_not_configured",
                "log_group": "control",
                "payload": {"store_id": store_id, "reason": reason},
            }},
        )
