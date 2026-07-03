"""자동제어 한 사이클: 센서 → decide() → 노드별 IR 발행 (Phase 1A).

manual_control_usecase와 같은 뼈대 — 사람이 누른 명령 대신 decide()가 계산한 명령.
"""
import logging
from dataclasses import dataclass

# Command = 허브로 내려보내는 IR 명령 1건 (target MAC + type + payload)
from app.core.ports.models import Command
# control_mapping = tempio 도메인 ↔ 알고리즘(greengorae_control) 데이터 변환 모음
from app.core.domain.services.control_mapping import (
    ControlMappingConfig,    # 제어 파라미터(setpoint·밴드·seed_gain 등) — Phase 2에서 control_policies로 대체 예정
    MissingReadingError,     # 센서 온도가 빠졌을 때 build_control_input이 던지는 예외
    build_control_input,     # 센서/외기/설정 → 알고리즘 입력(ControlInput)으로 묶기
    build_initial_state,     # 콜드스타트용 가짜 초기 상태(대각 seed W) 생성 — ★probing 생략판
    controller_config,       # ControlMappingConfig → 알고리즘 ControllerConfig 변환
)
# 아래 = 이 usecase가 외부에 요구하는 의존성. 실제 구현은 DI로 주입(테스트는 Fake).
from app.core.ports.controller_state_repository import ControllerStateRepository  # 상태(W 등) 저장/로드
from app.core.domain.services.aircon_service import AirconService                 # 에어컨+노드 조회 (도메인 서비스)
from app.core.domain.services.hub_service import HubService                       # 허브 조회 (도메인 서비스)
from app.core.domain.services.report_service import ReportService                 # 센서 측정값 조회 (도메인 서비스)
from app.core.domain.services.command_service import CommandService              # 명령 채번+DB로그+MQTT 발행

# ★ 알고리즘 본체. 순수함수 decide(input, state, config) → decision. greengorae_control 패키지(Xian).
from greengorae_control import decide

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AutoControlCycleResult:
    """한 사이클 결과 요약 (로깅·관측용, 불변)."""
    status: str            # OK / SKIPPED_NO_AIRCONS / SKIPPED_MISSING_READING
    aircon_count: int = 0  # 이 매장 에어컨 수
    commands_sent: int = 0 # 실제 발행에 성공한 IR 명령 수


class AutoControlUsecase:
    # 생성자 = 의존성 주입만. 실제 동작은 run_cycle. (헥사고널: usecase는 도메인 서비스만 알고 구현은 모름)
    def __init__(self, aircon_service: AirconService, hub_service: HubService,
                 report_service: ReportService, state_repo: ControllerStateRepository,
                 command_service: CommandService, config: ControlMappingConfig):
        self.aircon_service = aircon_service      # 에어컨+노드 조회용
        self.hub_service = hub_service            # 허브 조회용
        self.report_service = report_service      # 센서 온도 조회용
        self.state_repo = state_repo              # controller_state 저장/로드용
        self.command_service = command_service    # IR 발행용 (채번+로그+MQTT)
        self.config = config                      # 매장 제어 파라미터

    # 매장 1개에 대한 5분 1사이클. control loop가 매장마다 이걸 await로 호출.
    async def run_cycle(self, store_id: str, ambient_temperature: float) -> AutoControlCycleResult:
        logger.info("🏪 store %s 사이클 시작 (ambient=%s)", store_id, ambient_temperature)
        # [1] 이 매장의 에어컨+딸린 노드 묶음(AirconWithNodes) 조회 (aircon_service 경유)
        awns = self.aircon_service.list_by_store(store_id)
        if not awns:
            # 에어컨 0대 → 제어할 게 없음. 상태도 안 건드리고 즉시 종료.
            logger.info("⚠️ SKIP %s: SKIPPED_NO_AIRCONS (에어컨 0대)", store_id)
            return AutoControlCycleResult(status="SKIPPED_NO_AIRCONS")

        # [2] 정렬 계약: aircon.id 문자열 오름차순으로 zone/aircon 순서 고정
        #     ★W 행렬·명령 배열의 인덱스 순서가 매 사이클 같아야 상태(W) 해석이 안 깨짐.
        awns = sorted(awns, key=lambda a: str(a.aircon.id))
        logger.info("🏪 store %s 에어컨 %d대(정렬순): %s",
                    store_id, len(awns), [str(a.aircon.id) for a in awns])

        # [3] 최신 센서 측정값 수집 (report_service 경유) → {노드 id: 온도} 맵. 온도 None(미보고)인 노드는 제외.
        readings_by_mac = {
            rec.node_id: rec.temperature
            for rec in self.report_service.get_latest_sensors().values()
            if rec.temperature is not None
        }
        logger.info("🌡️ store %s 센서 리딩 %d건: %s",
                    store_id, len(readings_by_mac), readings_by_mac)

        # [4] 센서·외기·설정 → 알고리즘 입력으로 묶기
        try:
            control_input = build_control_input(
                awns, readings_by_mac, ambient_temperature, self.config)
        except MissingReadingError as exc:
            # 필요한 zone 온도가 빠짐 → 추측으로 제어하면 위험 → 이 사이클 건너뜀.
            # ★상태 로드 전에 처리 = 상태(W)를 안 건드림(부실 데이터로 학습 오염 방지).
            logger.info("⚠️ SKIP %s: SKIPPED_MISSING_READING (%s)", store_id, exc)
            logger.info("auto control skip store=%s: %s", store_id, exc)
            return AutoControlCycleResult(status="SKIPPED_MISSING_READING",
                                          aircon_count=len(awns))
        logger.info(
            "📥 입력: zone_temps=%s ambient=%s setpoint=%s inner=%s outer=%s occupied=%s",
            control_input.zone_temperatures, control_input.ambient_temperature,
            control_input.setpoint, control_input.inner_band,
            control_input.outer_band, control_input.occupied)

        # [5] 허브 mac 프리패치 (hub_service 경유): hub.id → hub.mac_address 맵 (발행 단계서 노드의 hub_id로 mac 찾으려고)
        hubs = self.hub_service.list_by_store(store_id)
        hubs_by_id = {str(hub.id): hub.mac_address for hub in hubs}

        # [6] 상태 로드 — 의도적으로 누락 판정(위 [4]) 후에 로드 → SKIP 시 상태 무접촉 (Phase 1A)
        state = self.state_repo.load(store_id)
        if state is None:
            # DB에 상태 없음(신규 매장) → 콜드스타트 가짜 상태(대각 seed W, phase=CONTROLLING).
            # ★probing 미구현이라 진짜 W 아님 — 머지 후 보강 대상.
            logger.info("📂 state 없음 → build_initial_state (store=%s)", store_id)
            state = build_initial_state(awns, self.config)
            logger.info("📂 state 초기화: phase=%s", state.phase.value)
        else:
            logger.info("📂 state 로드: phase=%s", state.phase.value)

        # [7] ★알고리즘 실행: 입력+상태+설정 → 결정. (현재 sync 호출 = 이벤트루프 블락 소지, 에어컨 적으면 무해)
        #     decision.commands_on / commands_temperature(에어컨별) + next_state(갱신된 W 등)
        decision = decide(control_input, state, controller_config(self.config))
        logger.info("🧠 decide → phase=%s commands_on=%s commands_temp=%s",
                    decision.next_state.phase.value,
                    decision.commands_on, decision.commands_temperature)
        logger.info(
            "🧠 telemetry: effort=%s violation=%s drift=%s λmin=%s gain_upd=%s(mag=%s)",
            decision.telemetry.control_effort,
            decision.telemetry.temperature_violation,
            decision.telemetry.drift_norm,
            decision.telemetry.excitation_lambda_min,
            decision.telemetry.gain_update_applied,
            decision.telemetry.gain_update_magnitude)
        # probe 진행 중이면 상세 진척도 로그 (phase==PROBING일 때만 probe_progress non-None)
        if decision.next_state.phase.value == "probing" and decision.next_state.probe_progress is not None:
            pp = decision.next_state.probe_progress
            logger.info(
                "🔬 probe step_index=%s cycles_in_step=%s collected_steps=%s "
                "collected_decay=%s trace_len=%s",
                pp.step_index, pp.cycles_in_step,
                len(pp.collected_steps), len(pp.collected_decay), len(pp.trace))

        # [8] 결정 → 에어컨별 IR 발행 (성공 건수 sent)
        sent = await self._emit(store_id, awns, decision, hubs_by_id)
        # [9] 갱신된 상태 저장 (append-only 스냅샷 1행 INSERT) → 다음 사이클이 이어받음
        self.state_repo.save(store_id, decision.next_state)
        logger.info("💾 저장: phase=%s (store=%s)", decision.next_state.phase.value, store_id)
        logger.info("🏪 store %s 사이클 완료 (발행 %d/%d)", store_id, sent, len(awns))
        return AutoControlCycleResult(status="OK", aircon_count=len(awns), commands_sent=sent)

    # 결정을 에어컨별로 풀어 IR 명령으로 발행. awns 순서 = [2]에서 고정한 순서 = 배열 인덱스 i와 일치.
    async def _emit(self, store_id, awns, decision, hubs_by_id: dict) -> int:
        sent = 0
        for i, awn in enumerate(awns):           # i = 에어컨 인덱스 (commands_on[i] 등과 매칭)
            ir_node = awn.ir_node
            if ir_node is None:
                # IR 송신 노드 없는 에어컨 → 보낼 길 없음, 경고하고 다음 에어컨으로
                logger.warning("⚠️ SKIP aircon %s: ir_node 없음 — 발행 skip", awn.aircon.id)
                continue
            hub_mac = hubs_by_id.get(str(ir_node.hub_id))
            if hub_mac is None:
                # 노드가 속한 허브 mac을 못 찾음 → 발행 불가, 경고하고 skip
                logger.warning(
                    "⚠️ SKIP aircon %s: hub_id=%s mac 미조회 — 발행 skip",
                    awn.aircon.id, ir_node.hub_id,
                )
                continue
            on = bool(decision.commands_on[i])   # 이 에어컨 켤지(True)/끌지(False)
            # IR 명령 1건 = 그 에어컨 IR노드 MAC 대상.
            # ★문자열 손직조 금지(TG-140) — 팩토리 경유로 펌웨어 계약(bool/uint) 직렬화.
            # 켜기: 냉방 모드 + 목표온도(소수 → 팩토리가 정수·clamp). 끄기: mode/temp None → 생략, power=False만.
            command = Command.build_ir_command(
                target=ir_node.mac_address,
                power=on,
                mode="COOL" if on else None,
                temp=decision.commands_temperature[i] if on else None,
            )
            logger.info("📡 aircon %s (idx=%d) → hub=%s node=%s: %s",
                        awn.aircon.id, i, hub_mac, ir_node.mac_address, command.payload)
            try:
                # 허브로 발행 (CommandService가 채번+DB로그+MQTT). 에어컨 하나 실패해도 루프 계속.
                await self.command_service.send_command(hub_mac, [command])
                sent += 1
            except Exception:
                logger.exception("auto control 발행 실패 store=%s aircon=%s", store_id, awn.aircon.id)
        return sent
