"""자동제어 한 사이클: 오버라이드 전이 → 게이트 판정 → 스케줄 resolve → decide() → IR 발행.

파이프라인 (10-구현계획.md §3-1 15단계):
[1] 에어컨+노드 조회
[2] 정렬 (aircon.id 오름차순 — W 행렬 인덱스 고정)
[3] 허브 프리패치 (hubs_by_id) — off/probe 발행에도 hub_mac 필요하므로 앞으로 hoist
[4] override 로드 + 상태전이 (transition_due_overrides)
[5] off 게이트: off 활성? → 진입엣지=IR OFF 발행+probe 취소+last_occupied=False·return /
                             steady=발행0·return
[6] 센서 리딩
[7] probe 게이트: probe 활성? → 독립 트랙(occupied=False 강제, PP 주입, 졸업 감지, return)
[8] schedule 로드 + resolve_schedule_state
[9] 맞춤주기: last_occupied vs occupied (하강엣지→OFF+return / false steady→return)
[10] build_control_input(occupied=True, setpoint=resolve값)
[11] state 로드 (콜드스타트=CONTROLLING)
[12] decide()
[13] 발행 (_emit)
[14] last_occupied 갱신 + state 저장
"""
import dataclasses
import logging
import time
from dataclasses import dataclass
from datetime import datetime

from greengorae_control import decide
from greengorae_control.domain.types import ControllerPhase, ProbeProgress

from app.core.domain.services.aircon_service import AirconService
from app.core.domain.services.command_service import CommandService
from app.core.domain.services.control_mapping import (
    ControlMappingConfig,
    MissingReadingError,
    build_control_input,
    build_initial_state,
    controller_config,
)
from app.core.domain.services.hub_service import HubService
from app.core.domain.services.report_service import ReportService
from app.core.domain.services.store_schedule import resolve_schedule_state
from app.core.ports.control_influence_repository import ControlInfluenceRepository
from app.core.ports.control_override_repository import ControlOverrideRepository
from app.core.ports.controller_state_repository import ControllerStateRepository
from app.core.ports.models import Command
from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AutoControlCycleResult:
    """한 사이클 결과 요약 (로깅·관측용, 불변)."""
    status: str            # OK / SKIPPED_NO_AIRCONS / SKIPPED_MISSING_READING / OFF_GATE / OFF_STEADY / PROBE_TRACK / FELL_EDGE / FALSE_STEADY
    aircon_count: int = 0
    commands_sent: int = 0


class AutoControlUsecase:
    def __init__(
        self,
        aircon_service: AirconService,
        hub_service: HubService,
        report_service: ReportService,
        state_repo: ControllerStateRepository,
        command_service: CommandService,
        config: ControlMappingConfig,
        store_repo: SensorRepository,
        override_repo: ControlOverrideRepository,
        influence_repo: ControlInfluenceRepository | None = None,
    ):
        self.aircon_service = aircon_service
        self.hub_service = hub_service
        self.report_service = report_service
        self.state_repo = state_repo
        self.command_service = command_service
        self.config = config
        self.store_repo = store_repo
        self.override_repo = override_repo
        self.influence_repo = influence_repo

    async def run_cycle(
        self,
        store_id: str,
        ambient_temperature: float,
        *,
        now: datetime,
    ) -> AutoControlCycleResult:
        if now.tzinfo is None:
            raise ValueError("now must be timezone-aware")
        logger.info(
            "🏪 store %s 사이클 시작 (ambient=%s now=%s)",
            store_id, ambient_temperature, now.isoformat(),
            extra={"_obs": {
                "event": "control_cycle_start",
                "log_group": "control",
                "payload": {
                    "store_id": store_id,
                    "ambient_temperature": ambient_temperature,
                    "tick_id": now.isoformat(),
                },
            }},
        )

        # ─── [1] 에어컨+노드 조회 ─────────────────────────────────────────────
        awns = self.aircon_service.list_by_store(store_id)
        if not awns:
            logger.warning(
                "⚠️ SKIP %s: SKIPPED_NO_AIRCONS", store_id,
                extra={"_obs": {
                    "event": "control_skip_no_aircons",
                    "log_group": "control",
                    "payload": {"store_id": store_id},
                }},
            )
            return AutoControlCycleResult(status="SKIPPED_NO_AIRCONS")

        # ─── [2] 정렬 ─────────────────────────────────────────────────────────
        awns = sorted(awns, key=lambda a: str(a.aircon.id))
        logger.info("🏪 store %s 에어컨 %d대: %s", store_id, len(awns), [str(a.aircon.id) for a in awns])

        # ─── [3] 허브 프리패치 ───────────────────────────────────────────────
        hubs = self.hub_service.list_by_store(store_id)
        hubs_by_id = {str(hub.id): hub.mac_address for hub in hubs}

        # ─── [4] override 로드 + 상태전이 ────────────────────────────────────
        effective_active, newly_activated = self.override_repo.transition_due_overrides(
            store_id, now
        )
        newly_ids = {o.id for o in newly_activated}
        logger.info(
            "🔀 override: active=%d newly_activated=%d",
            len(effective_active), len(newly_activated),
        )

        # ─── [5] off 게이트 ───────────────────────────────────────────────────
        off_overrides = [o for o in effective_active if o.kind == "off"]
        if off_overrides:
            off_is_new = any(o.id in newly_ids for o in off_overrides)

            if off_is_new:
                # 진입엣지: probe cancel (newly_activated 트리거) + 항상 IR OFF 발행
                logger.info("🔴 off 진입엣지 → probe cancel + IR OFF 발행 (store=%s)", store_id)
                probe_actives = [o for o in effective_active if o.kind == "probe"]
                for probe_ov in probe_actives:
                    self.override_repo.cancel(probe_ov.id)
                    _s = self.state_repo.load(store_id)
                    if _s is not None and _s.phase == ControllerPhase.PROBING:
                        self.state_repo.save(
                            store_id,
                            dataclasses.replace(
                                _s,
                                phase=ControllerPhase.CONTROLLING,
                                probe_progress=None,
                            ),
                        )
                sent = await self._emit_off(store_id, awns, hubs_by_id)
                reachable = len([a for a in awns if a.ir_node is not None and hubs_by_id.get(str(a.ir_node.hub_id))])
                if sent == reachable:
                    self.store_repo.save_last_occupied(store_id, False)
                else:
                    logger.warning("⚠️ off 진입 일부 발행 실패(%d/%d) — last_occupied 미갱신, 다음 tick 재시도", sent, reachable)
                return AutoControlCycleResult(status="OFF_GATE", aircon_count=len(awns), commands_sent=sent)
            else:
                # steady: last_occupied 확정 여부로 발행 결정 (C2: 부분실패 재시도)
                last_occupied_off = self.store_repo.get_last_occupied(store_id)
                if last_occupied_off is False:
                    logger.info("🔴 off steady — 발행 없음 (store=%s)", store_id)
                    return AutoControlCycleResult(status="OFF_STEADY", aircon_count=len(awns))
                # last_occupied != False → 진입 OFF 미완, 재발행
                logger.info("🔴 off steady 재시도 (last_occupied=%s store=%s)", last_occupied_off, store_id)
                sent = await self._emit_off(store_id, awns, hubs_by_id)
                reachable = len([a for a in awns if a.ir_node is not None and hubs_by_id.get(str(a.ir_node.hub_id))])
                if sent == reachable:
                    self.store_repo.save_last_occupied(store_id, False)
                else:
                    logger.warning("⚠️ off steady 재시도 일부 실패(%d/%d) — last_occupied 미갱신", sent, reachable)
                return AutoControlCycleResult(status="OFF_GATE", aircon_count=len(awns), commands_sent=sent)

        # ─── [6] 센서 리딩 ───────────────────────────────────────────────────
        readings_by_mac = {
            rec.node_id: rec.temperature
            for rec in self.report_service.get_latest_sensors().values()
            if rec.temperature is not None
        }
        logger.info("🌡️ 센서 리딩 %d건: %s", len(readings_by_mac), readings_by_mac)

        # ─── [7] probe 게이트 — 독립 트랙 ───────────────────────────────────
        probe_overrides = [o for o in effective_active if o.kind == "probe"]
        if probe_overrides:
            probe_ov = probe_overrides[0]
            logger.info("🔬 probe 트랙 (store=%s, override_id=%s)", store_id, probe_ov.id)

            # 센서 없으면 skip (probe도 온도 입력 필요)
            try:
                ctrl_input = build_control_input(
                    awns, readings_by_mac, ambient_temperature, self.config,
                    occupied=False,  # M3 우회: 스텝 전진 조건
                )
            except MissingReadingError as exc:
                logger.warning(
                    "⚠️ SKIP probe %s: %s", store_id, exc,
                    extra={"_obs": {
                        "event": "control_skip_no_reading",
                        "log_group": "control",
                        "payload": {
                            "store_id": store_id,
                            "phase": ControllerPhase.PROBING.value,
                            "reason": str(exc),
                        },
                    }},
                )
                return AutoControlCycleResult(status="SKIPPED_MISSING_READING", aircon_count=len(awns))

            state = self.state_repo.load(store_id)
            if state is None:
                state = self._cold_start_state(awns, store_id)
            else:
                state = self._validate_state_dimensions(state, awns, store_id)

            # 진입엣지: phase != PROBING → ProbeProgress 주입 (decide는 pp 생성 안 함)
            if state.phase != ControllerPhase.PROBING:
                _from_phase = state.phase.value
                state = dataclasses.replace(
                    state,
                    phase=ControllerPhase.PROBING,
                    probe_progress=ProbeProgress(
                        step_index=0, cycles_in_step=0,
                        trace=[], collected_steps=[], collected_decay=[],
                    ),
                )
                logger.info(
                    "🔬 probe 진입엣지: phase→PROBING, ProbeProgress 초기화",
                    extra={"_obs": {
                        "event": "control_state_transition",
                        "log_group": "control",
                        "payload": {
                            "store_id": store_id,
                            "override_id": str(probe_ov.id),
                            "from_phase": _from_phase,
                            "to_phase": ControllerPhase.PROBING.value,
                        },
                    }},
                )

            decision = decide(ctrl_input, state, controller_config(self.config))

            # 졸업 감지: PROBING→CONTROLLING 전환 (식별된 W가 next_state.prediction_gain에 실림)
            graduated = (state.phase == ControllerPhase.PROBING
                         and decision.next_state.phase == ControllerPhase.CONTROLLING)

            # P2-6: 발행 부분실패 시 state 저장 보류 (열분석 오염 방지)
            sent = await self._emit(store_id, awns, decision, hubs_by_id)
            reachable_probe = len([a for a in awns if a.ir_node is not None and hubs_by_id.get(str(a.ir_node.hub_id))])
            self.store_repo.save_last_occupied(store_id, False)
            if graduated:
                # 졸업틱: 힘들게 식별한 W를 **발행 성공과 무관하게 먼저 저장** → 그 뒤 mark_done.
                # (졸업틱=free-decay라 전 AC OFF, 발행은 OFF뿐이라 부분실패 영향 작음.) mark_done을
                # 저장보다 앞에 두면, 부분발행 실패로 next_state 미저장 + override만 done → 다음 틱
                # C1 가드가 prior(가짜 seed 대각)로 폴백해 학습 W가 조용히 소실된다 — 그걸 방지.
                self.state_repo.save(store_id, decision.next_state)
                self.override_repo.mark_done(probe_ov.id)
                logger.info(
                    "🎓 probe 졸업: 학습 W 저장 + override done (store=%s)", store_id,
                    extra={"_obs": {
                        "event": "control_state_transition",
                        "log_group": "control",
                        "payload": {
                            "store_id": store_id,
                            "override_id": str(probe_ov.id),
                            "from_phase": ControllerPhase.PROBING.value,
                            "to_phase": ControllerPhase.CONTROLLING.value,
                        },
                    }},
                )
            elif sent < reachable_probe:
                logger.warning(
                    "⚠️ probe 발행 부분실패(%d/%d) — state 저장 보류, 다음 tick 재시도 (store=%s)",
                    sent, reachable_probe, store_id,
                )
            else:
                self.state_repo.save(store_id, decision.next_state)
            _probe_obs = {"_obs": {
                "event": "control_probe_send",
                "log_group": "control",
                "payload": {
                    "store_id": store_id,
                    "sent": sent,
                    "reachable": reachable_probe,
                    "phase": ControllerPhase.PROBING.value,
                },
            }}
            if sent == 0:
                logger.warning("🔬 probe 트랙 완료 sent=%d (발행 0)", sent, extra=_probe_obs)
            else:
                logger.info("🔬 probe 트랙 완료 sent=%d", sent, extra=_probe_obs)
            return AutoControlCycleResult(status="PROBE_TRACK", aircon_count=len(awns), commands_sent=sent)

        # ─── [8] schedule 로드 + resolve ─────────────────────────────────────
        schedule = self.store_repo.get_store_schedule(store_id)
        if schedule is None:
            logger.warning("⚠️ get_store_schedule → None (store=%s), occupied=False 폴백", store_id)
            from app.core.domain.models.schedule import StoreSchedule
            schedule = StoreSchedule()
        schedule_state = resolve_schedule_state(schedule, effective_active, now)
        occupied = schedule_state.occupied
        setpoint = schedule_state.setpoint if schedule_state.setpoint is not None else self.config.setpoint
        logger.info("📅 resolve: occupied=%s setpoint=%s", occupied, setpoint)

        # ─── [9] 맞춤주기 (decide 앞! 이중발행 방지) ─────────────────────────
        last_occupied = self.store_repo.get_last_occupied(store_id)
        logger.info("⚖️ last_occupied=%s occupied=%s", last_occupied, occupied)

        if last_occupied is True and occupied is False:
            # 하강엣지: True→False → OFF 발행 + last_occupied=False → return
            logger.info("📉 하강엣지(True→False): hub별 OFF 발행 (store=%s)", store_id)
            sent = await self._emit_off(store_id, awns, hubs_by_id)
            reachable_count = len([
                a for a in awns
                if a.ir_node is not None and hubs_by_id.get(str(a.ir_node.hub_id))
            ])
            if sent >= reachable_count:
                self.store_repo.save_last_occupied(store_id, False)
            else:
                logger.warning("⚠️ 하강엣지 일부 발행 실패(%d/%d) — last_occupied 미갱신, 다음 tick 재시도", sent, reachable_count)
            return AutoControlCycleResult(status="FELL_EDGE", aircon_count=len(awns), commands_sent=sent)

        if last_occupied is False and occupied is False:
            # false steady: 관망, 발행 0 → return (매tick 발행 금지)
            logger.info("🔇 false steady — 발행 없음 (store=%s)", store_id)
            return AutoControlCycleResult(status="FALSE_STEADY", aircon_count=len(awns))

        # last_occupied is None (첫 배포·재기동) → 엣지 판정 보류, 아래로 계속
        # last_occupied is True and occupied is True → 계속 진행

        # ─── [10] build_control_input ────────────────────────────────────────
        # 센서 없으면 skip
        # occupied: 하강엣지·false steady는 위에서 return되므로 여기 도달하면
        #   · last_occupied=True, occupied=True (true→true)
        #   · last_occupied=None (첫 배포, 엣지 판정 보류 — occupied대로 전달)
        try:
            ctrl_input = build_control_input(
                awns, readings_by_mac, ambient_temperature, self.config,
                occupied=occupied,
                setpoint=setpoint,
            )
        except MissingReadingError as exc:
            logger.warning(
                "⚠️ SKIP %s: SKIPPED_MISSING_READING (%s)", store_id, exc,
                extra={"_obs": {
                    "event": "control_skip_no_reading",
                    "log_group": "control",
                    "payload": {
                        "store_id": store_id,
                        "phase": "CONTROLLING",
                        "reason": str(exc),
                    },
                }},
            )
            return AutoControlCycleResult(status="SKIPPED_MISSING_READING", aircon_count=len(awns))

        logger.info(
            "📥 입력: zone_temps=%s ambient=%s setpoint=%s occupied=%s",
            ctrl_input.zone_temperatures, ctrl_input.ambient_temperature,
            ctrl_input.setpoint, ctrl_input.occupied,
        )

        # ─── [11] state 로드 ─────────────────────────────────────────────────
        state = self.state_repo.load(store_id)
        if state is None:
            logger.info("📂 콜드스타트 → build_initial_state (store=%s)", store_id)
            state = self._cold_start_state(awns, store_id)
        else:
            # R2: 에어컨 구성 변경 시 옛 state 폐기 (차원 불일치 → IndexError 방지)
            state = self._validate_state_dimensions(state, awns, store_id)
            # C1: leaked PROBING 가드 — probe override 없는데 state가 PROBING이면 CONTROLLING 리셋
            if state.phase == ControllerPhase.PROBING:
                probe_actives_normal = [o for o in effective_active if o.kind == "probe"]
                if not probe_actives_normal:
                    logger.warning(
                        "⚠️ leaked PROBING 감지: probe override 없음 → CONTROLLING 강제 리셋 (store=%s)",
                        store_id,
                    )
                    state = dataclasses.replace(state, phase=ControllerPhase.CONTROLLING, probe_progress=None)
        logger.info("📂 state: phase=%s", state.phase.value)

        # ─── [12] decide ─────────────────────────────────────────────────────
        _decide_start = time.monotonic()
        decision = decide(ctrl_input, state, controller_config(self.config))
        _decide_ms = round((time.monotonic() - _decide_start) * 1000, 3)
        logger.info(
            "🧠 decide → phase=%s commands_on=%s commands_temp=%s",
            decision.next_state.phase.value,
            decision.commands_on, decision.commands_temperature,
            extra={"_obs": {
                "event": "control_decide",
                "log_group": "control",
                "payload": {
                    "store_id": store_id,
                    "phase": state.phase.value,
                    "ambient_temp_c": ctrl_input.ambient_temperature,
                    "target_temp_c": ctrl_input.setpoint,
                    "aircon_count": len(awns),
                    "next_phase": decision.next_state.phase.value,
                    "decision_on_count": sum(1 for on in decision.commands_on if on),
                    "decision_commands_on": [bool(on) for on in decision.commands_on],
                    "decision_commands_temp": list(decision.commands_temperature),
                    "duration_ms": _decide_ms,
                },
            }},
        )

        # ─── [13] 발행 ───────────────────────────────────────────────────────
        sent = await self._emit(store_id, awns, decision, hubs_by_id)

        reachable_count = len([
            a for a in awns
            if a.ir_node is not None and hubs_by_id.get(str(a.ir_node.hub_id))
        ])
        if reachable_count == 0:
            logger.warning(
                "⚠️ reachable=0 인데 성공 저장 (store=%s, sent=%d)", store_id, sent,
                extra={"_obs": {
                    "event": "control_no_reachable",
                    "log_group": "control",
                    "payload": {
                        "store_id": store_id,
                        "reachable_count": reachable_count,
                        "sent": sent,
                    },
                }},
            )

        # ─── [14] last_occupied 갱신 + state 저장 ────────────────────────────
        self.store_repo.save_last_occupied(store_id, occupied)
        self.state_repo.save(store_id, decision.next_state)
        logger.info("💾 저장: phase=%s last_occupied=%s (store=%s)", decision.next_state.phase.value, occupied, store_id)
        logger.info("🏪 store %s 사이클 완료 (발행 %d/%d)", store_id, sent, len(awns))
        return AutoControlCycleResult(status="OK", aircon_count=len(awns), commands_sent=sent)

    def _cold_start_state(self, awns, store_id: str):
        """콜드스타트 ControllerState 생성 — 구조 seed prior(influences) 주입.

        influence_repo가 배선돼 있으면 매장 영향행을 로드해 prediction_gain을
        [zone, aircon]로 materialize한다(TG-158). 미배선·로드실패·빈 결과면
        build_initial_state가 seed_gain*eye로 폴백(무회귀).
        """
        influences = None
        if self.influence_repo is not None:
            try:
                influences = self.influence_repo.load_active_influences_by_store(store_id)
            except Exception:
                logger.exception("⚠️ 영향행렬 로드 실패 → seed_gain*eye 폴백 (store=%s)", store_id)
                influences = None
        return build_initial_state(awns, self.config, influences=influences)

    def _validate_state_dimensions(self, state, awns, store_id: str):
        """R2/C3(TG-170) 토폴로지 가드 — 구성 변경 시 옛 state 폐기, 동일하면 학습 W 보존.

        비교 키(값이 아니라 토폴로지):
          (a) aircon_order 값-일치 — 에어컨 추가·제거·순서 변경 감지(2026-07-04 IndexError 방지, 유지).
          (b) prediction_gain.shape == (N, M) — sensor 증설/축소 등 shape 변화 감지(C3 신규).
          (c) len(zone_order) == N — zone 수 변화 감지(C3 신규).
        ★zone_order **값**은 절대 비교하지 않는다: TG-170으로 zone_order가 aircon-id alias→sensor-id로
          재정의되면, 값비교 시 기존 1:1 매장이 전부 오탐 reseed되어 학습 W가 전멸한다(정본 계약 위반).
        토폴로지 동일(1:1 shape 불변)이면 W를 그대로 보존하고, zone_order 라벨(→sensor-id)과
        schema_version=3만 정합 맞춘다. Option A(행=aircon-행 순서)라 이 재라벨은 순열 없는 안전한 relabel.
        토폴로지 불일치 = 학습 gain도 물리와 안 맞으므로 콜드스타트가 안전(옳은 리셋).
        """
        current_aircon_order = [str(a.aircon.id) for a in awns]  # M
        # str 정규화 — postgres roundtrip은 str, in-memory는 UUID 객체 그대로일 수 있음
        current_zone_order = [str(a.sensor_node.id) for a in awns if a.sensor_node is not None]  # N
        n, m = len(current_zone_order), len(current_aircon_order)
        state_aircon = [str(x) for x in state.aircon_order]
        gain_shape = tuple(state.prediction_gain.shape)
        if state_aircon != current_aircon_order or gain_shape != (n, m) or len(state.zone_order) != n:
            logger.warning(
                "⚠️ 토폴로지 변경 감지 (state aircon=%d shape=%s zone=%d / 현재 N=%d M=%d) → 콜드스타트 재생성 (store=%s)",
                len(state.aircon_order), gain_shape, len(state.zone_order), n, m, store_id,
            )
            return self._cold_start_state(awns, store_id)
        # PRESERVE: 학습 W 유지. zone_order 라벨(=sensor-id)·schema_version=3 정합만 맞춤(순열 없음).
        if [str(z) for z in state.zone_order] != current_zone_order or state.schema_version != 3:
            return dataclasses.replace(state, zone_order=list(current_zone_order), schema_version=3)
        return state

    async def _emit(self, store_id: str, awns, decision, hubs_by_id: dict) -> int:
        """decide() 결과를 에어컨별 IR 명령으로 발행. awns 순서 = [2]에서 고정."""
        sent = 0
        for i, awn in enumerate(awns):
            ir_node = awn.ir_node
            if ir_node is None:
                logger.warning("⚠️ SKIP aircon %s: ir_node 없음", awn.aircon.id)
                continue
            hub_mac = hubs_by_id.get(str(ir_node.hub_id))
            if hub_mac is None:
                logger.warning("⚠️ SKIP aircon %s: hub mac 미조회", awn.aircon.id)
                continue
            on = bool(decision.commands_on[i])
            command = Command.build_ir_command(
                target=ir_node.mac_address,
                power=on,
                mode="COOL" if on else None,
                temp=decision.commands_temperature[i] if on else None,
            )
            logger.info("📡 aircon %s (idx=%d) → hub=%s: %s", awn.aircon.id, i, hub_mac, command.payload)
            try:
                await self.command_service.send_command(hub_mac, [command])
                sent += 1
                logger.info(
                    "✅ IR 발행 성공 store=%s aircon=%s", store_id, awn.aircon.id,
                    extra={"_obs": {
                        "event": "control_ir_send",
                        "log_group": "control",
                        "payload": {
                            "store_id": store_id,
                            "aircon_id": str(awn.aircon.id),
                            "hub_id": str(ir_node.hub_id),
                            "node_id": str(ir_node.id),
                            "command_type": command.type,
                            "action": "power_on" if on else "power_off",
                            "cmd_id": command.cmd_id,
                            "source": "auto_control",
                        },
                    }},
                )
            except Exception:
                logger.exception(
                    "❌ 발행 실패 store=%s aircon=%s", store_id, awn.aircon.id,
                    extra={"_obs": {
                        "event": "control_ir_send_failed",
                        "log_group": "control",
                        "payload": {
                            "store_id": store_id,
                            "aircon_id": str(awn.aircon.id),
                            "hub_id": str(ir_node.hub_id),
                            "node_id": str(ir_node.id),
                            "command_type": command.type,
                        },
                    }},
                )
        return sent

    async def _emit_off(self, store_id: str, awns, hubs_by_id: dict) -> int:
        """OFF 전용 루프 — decision 없이 hub별 power=False 1건씩 발행.

        _emit 재사용 불가(_emit은 decision.commands_on/temperature에 의존).
        실패 시 그 에어컨만 스킵하고 계속 (부분 실패 보상은 last_occupied 미갱신으로 호출처에서 처리).
        """
        sent = 0
        for awn in awns:
            ir_node = awn.ir_node
            if ir_node is None:
                continue
            hub_mac = hubs_by_id.get(str(ir_node.hub_id))
            if hub_mac is None:
                logger.warning("⚠️ SKIP aircon %s: hub mac 미조회 (OFF 발행)", awn.aircon.id)
                continue
            command = Command.build_ir_command(
                target=ir_node.mac_address,
                power=False,
            )
            logger.info("📡 OFF aircon %s → hub=%s", awn.aircon.id, hub_mac)
            try:
                await self.command_service.send_command(hub_mac, [command])
                sent += 1
                logger.info(
                    "✅ IR OFF 발행 성공 store=%s aircon=%s", store_id, awn.aircon.id,
                    extra={"_obs": {
                        "event": "control_ir_send",
                        "log_group": "control",
                        "payload": {
                            "store_id": store_id,
                            "aircon_id": str(awn.aircon.id),
                            "hub_id": str(ir_node.hub_id),
                            "node_id": str(ir_node.id),
                            "command_type": command.type,
                            "action": "power_off",
                            "cmd_id": command.cmd_id,
                            "source": "auto_control",
                        },
                    }},
                )
            except Exception:
                logger.exception(
                    "❌ OFF 발행 실패 store=%s aircon=%s", store_id, awn.aircon.id,
                    extra={"_obs": {
                        "event": "control_ir_send_failed",
                        "log_group": "control",
                        "payload": {
                            "store_id": store_id,
                            "aircon_id": str(awn.aircon.id),
                            "hub_id": str(ir_node.hub_id),
                            "node_id": str(ir_node.id),
                            "command_type": command.type,
                        },
                    }},
                )
        return sent
