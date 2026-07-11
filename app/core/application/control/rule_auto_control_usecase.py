"""규칙 기반 자동제어 한 사이클 — decide()(W행렬/probe) 대체.

준형 스펙 `docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md`.
기존 AutoControlUsecase와 같은 인터페이스(run_cycle)지만 phase 머신 + 밴드 + 주방 FSM으로
매장을 제어한다. 스케줄러(ControlScheduler)·off 오버라이드·IR 발행 경로·allowlist 게이트는
그대로 재사용 → 로키 틱 로그·CommandLog·ACK·대시보드가 전부 살아난다.
"""
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

from app.common.config import Settings
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.command_service import CommandService
from app.core.domain.services.hub_service import HubService
from app.core.domain.services.report_service import ReportService
from app.core.domain.services.store_schedule import resolve_schedule_state
from app.core.domain.services.rule_control import (
    Phase, resolve_phase, target_follow_decision, kitchen_fsm_step, KitchenState,
)
from app.core.ports.control_override_repository import ControlOverrideRepository
from app.core.ports.models import Command
from app.core.ports.repository import SensorRepository
from app.core.ports.rule_control_state_repository import RuleControlStateRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AutoControlCycleResult:
    status: str
    aircon_count: int = 0
    commands_sent: int = 0


class RuleAutoControlUsecase:
    def __init__(
        self,
        aircon_service: AirconService,
        hub_service: HubService,
        report_service: ReportService,
        command_service: CommandService,
        store_repo: SensorRepository,
        override_repo: ControlOverrideRepository,
        rule_state_repo: RuleControlStateRepository,
        settings: Settings,
    ):
        self.aircon_service = aircon_service
        self.hub_service = hub_service
        self.report_service = report_service
        self.command_service = command_service
        self.store_repo = store_repo
        self.override_repo = override_repo
        self.rule_state_repo = rule_state_repo
        self.s = settings

    async def run_cycle(
        self, store_id: str, ambient_temperature: float, *, now: datetime,
    ) -> AutoControlCycleResult:
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")

        awns = self.aircon_service.list_by_store(store_id)
        if not awns:
            return AutoControlCycleResult(status="SKIPPED_NO_AIRCONS")
        awns = sorted(awns, key=lambda a: str(a.aircon.id))
        hubs_by_id = {str(h.id): h.mac_address for h in self.hub_service.list_by_store(store_id)}

        effective_active, _newly = self.override_repo.transition_due_overrides(store_id, now)

        state = self.rule_state_repo.load(store_id) or {"aircons": {}, "kitchen": {}}
        state.setdefault("aircons", {})
        state.setdefault("kitchen", {})

        # ─── off 오버라이드: 전부에 우선 (사장 수동 OFF가 항상 이김) ───
        if any(o.kind == "off" for o in effective_active):
            sent = 0
            for awn in awns:
                sent += await self._emit_raw(store_id, awn, hubs_by_id, power=False)
                state["aircons"][str(awn.aircon.id)] = _mk(False, None, None, now)
            self.rule_state_repo.save(store_id, state)
            self.store_repo.save_last_occupied(store_id, False)
            return AutoControlCycleResult("OFF_GATE", len(awns), sent)

        readings = {
            rec.node_id: rec.temperature
            for rec in self.report_service.get_latest_sensors().values()
            if rec.temperature is not None
        }

        schedule = self.store_repo.get_store_schedule(store_id)
        if schedule is None:
            from app.core.domain.models.schedule import StoreSchedule
            schedule = StoreSchedule()
        sched_state = resolve_schedule_state(schedule, effective_active, now)
        setpoint = float(sched_state.setpoint) if sched_state.setpoint is not None else 23.0
        phase = resolve_phase(schedule, now, self.s.pre_open_minutes, self.s.pre_close_fan_minutes)

        logger.info(
            "🧭 rule cycle store=%s phase=%s setpoint=%s aircons=%d",
            store_id, phase.value, setpoint, len(awns),
            extra={"_obs": {"event": "rule_control_tick", "log_group": "control",
                            "payload": {"store_id": store_id, "phase": phase.value,
                                        "setpoint": setpoint, "aircon_count": len(awns)}}},
        )

        sent = 0
        occupied = phase in (Phase.PRE_OPEN, Phase.OPEN, Phase.PRE_CLOSE)
        for awn in awns:
            try:
                sent += await self._control_aircon(
                    store_id, awn, hubs_by_id, phase, setpoint, readings, state, now,
                )
            except Exception:
                logger.exception("⚠️ rule control 실패 store=%s aircon=%s", store_id, awn.aircon.id)

        self.rule_state_repo.save(store_id, state)
        self.store_repo.save_last_occupied(store_id, occupied)
        return AutoControlCycleResult("OK", len(awns), sent)

    async def _control_aircon(self, store_id, awn, hubs_by_id, phase, setpoint, readings, state, now):
        key = str(awn.aircon.id)
        mac = awn.sensor_node.mac_address if awn.sensor_node else None
        temp = readings.get(mac) if mac else None
        is_kitchen = mac is not None and mac.upper() == self.s.kitchen_sensor_mac.upper()

        if phase == Phase.PRE_OPEN:
            return await self._emit(store_id, awn, hubs_by_id, state, now,
                                    "COOL", int(round(setpoint)), "MEDIUM", force=True)
        if phase == Phase.PRE_CLOSE:
            return await self._emit(store_id, awn, hubs_by_id, state, now,
                                    "FAN", None, "MEDIUM", force=True)
        if phase == Phase.OPEN:
            cur = state["aircons"].get(key)
            if cur is None:  # 콜드스타트 → COOL 목표 1회(쾌적 안전 기본)
                return await self._emit(store_id, awn, hubs_by_id, state, now,
                                        "COOL", int(round(setpoint)), "MEDIUM", force=True)
            if temp is None:  # 센서 stale/없음 → 관망
                return 0
            # 실온 목표 추종: 직전 발행 setpoint(COOL이었을 때만)와 직전 온도로 판정
            prev_temp = cur.get("last_temp")
            cur_sp = cur.get("setpoint") if cur.get("mode") == "COOL" else None
            mode, sp = target_follow_decision(
                temp, prev_temp, setpoint, cur_sp,
                self.s.control_deadband_c, self.s.control_setpoint_step,
                self.s.control_min_setpoint,
            )
            sent = 0
            if mode == "COOL":
                sent = await self._emit(store_id, awn, hubs_by_id, state, now,
                                        "COOL", sp, "MEDIUM")
            elif mode == "FAN":
                sent = await self._emit(store_id, awn, hubs_by_id, state, now,
                                        "FAN", None, "MEDIUM")
            # last_temp 갱신 (발행 여부 무관 — 다음 틱 추세 판정용)
            if key in state["aircons"]:
                state["aircons"][key]["last_temp"] = temp
            return sent
        # CLOSED
        if is_kitchen:
            return await self._kitchen(store_id, awn, hubs_by_id, temp, state, now)
        return await self._want_off(store_id, awn, hubs_by_id, state, now)

    async def _kitchen(self, store_id, awn, hubs_by_id, temp, state, now):
        if temp is None:
            return 0
        k = state.get("kitchen") or {}
        kstate = KitchenState(k.get("phase", "IDLE"),
                              datetime.fromisoformat(k["vent_started"]) if k.get("vent_started") else None)
        action, new = kitchen_fsm_step(
            kstate, temp, now,
            hot=self.s.kitchen_hot_c, cool_done=self.s.kitchen_cool_done_c,
            target=self.s.kitchen_target_c, vent=timedelta(minutes=self.s.kitchen_vent_minutes),
        )
        state["kitchen"] = {"phase": new.phase,
                            "vent_started": new.vent_started.isoformat() if new.vent_started else None}
        if action is None:
            return 0
        mode, temp_arg, fan = action
        if mode == "OFF":
            return await self._want_off(store_id, awn, hubs_by_id, state, now)
        # 야간 COOL은 유실 대비 30분 재전송(reassert)
        reassert = timedelta(minutes=30) if mode == "COOL" else None
        return await self._emit(store_id, awn, hubs_by_id, state, now,
                                mode, temp_arg, fan, force=True, reassert=reassert)

    async def _want_off(self, store_id, awn, hubs_by_id, state, now):
        """드라이-오프: 냉방 중이면 송풍 거쳐(≥pre_close_fan_minutes) OFF."""
        key = str(awn.aircon.id)
        cur = state["aircons"].get(key)
        if cur and cur.get("mode") == "COOL":
            return await self._emit(store_id, awn, hubs_by_id, state, now, "FAN", None, "MEDIUM", force=True)
        if cur and cur.get("mode") == "FAN":
            since = datetime.fromisoformat(cur["since"])
            if now - since < timedelta(minutes=self.s.pre_close_fan_minutes):
                return 0  # 아직 건조 중
        return await self._emit(store_id, awn, hubs_by_id, state, now, "OFF", None, None, force=True)

    async def _emit(self, store_id, awn, hubs_by_id, state, now,
                    mode, temp, fan, *, force=False, reassert=None) -> int:
        key = str(awn.aircon.id)
        power = mode != "OFF"
        target = {"mode": mode, "setpoint": temp, "fan": fan}
        cur = state["aircons"].get(key)
        if cur and cur.get("mode") == mode and cur.get("setpoint") == temp and cur.get("fan") == fan:
            if reassert is None or now - datetime.fromisoformat(cur["sent_at"]) < reassert:
                return 0
        else:
            tweak_only = cur is not None and cur.get("mode") == mode
            if not force and tweak_only and cur and \
                    now - datetime.fromisoformat(cur["sent_at"]) < timedelta(seconds=self.s.control_min_command_interval_seconds):
                return 0
        sent = await self._emit_raw(store_id, awn, hubs_by_id, power=power,
                                    mode=(mode if power else None), temp=temp, fan=fan)
        # since=상태 진입 시각(모드 바뀔 때만 갱신), sent_at=마지막 발행
        since = cur["since"] if (cur and cur.get("mode") == mode) else now.isoformat()
        state["aircons"][key] = {"mode": mode, "setpoint": temp, "fan": fan,
                                 "since": since, "sent_at": now.isoformat()}
        return sent

    async def _emit_raw(self, store_id, awn, hubs_by_id, *, power, mode=None, temp=None, fan=None) -> int:
        ir = awn.ir_node
        if ir is None:
            return 0
        hub_mac = hubs_by_id.get(str(ir.hub_id))
        if hub_mac is None:
            return 0
        command = Command.build_ir_command(target=ir.mac_address, power=power,
                                           mode=mode, temp=temp, fan=fan)
        await self.command_service.send_command(hub_mac, [command])
        # 대시보드 명령뷰 가시성: device_commands에도 기록(best-effort, 관측용).
        # send_command가 cmd_id를 채번한 뒤라 command.cmd_id가 채워져 있다.
        try:
            self.store_repo.record_rule_device_command(
                command.cmd_id, awn.aircon.id, ir.id, ir.hub_id, command.payload,
            )
        except Exception:
            logger.warning("device_command 기록 실패(관측용, 무시) store=%s aircon=%s",
                           store_id, awn.aircon.id, exc_info=True)
        logger.info("📡 rule emit store=%s aircon=%s power=%s mode=%s temp=%s fan=%s",
                    store_id, awn.aircon.id, power, mode, temp, fan)
        return 1


def _mk(power, mode, fan, now):
    return {"mode": "OFF" if not power else mode, "setpoint": None, "fan": fan,
            "since": now.isoformat(), "sent_at": now.isoformat()}
