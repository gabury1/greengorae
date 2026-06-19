"""자동제어 한 사이클: 센서 → decide() → 노드별 IR 발행 (Phase 1A).

manual_control_usecase와 같은 뼈대 — 사람이 누른 명령 대신 decide()가 계산한 명령.
"""
import logging
from dataclasses import dataclass

from app.core.ports.models import Command
from app.core.domain.services.control_mapping import (
    ControlMappingConfig,
    MissingReadingError,
    build_control_input,
    build_initial_state,
    controller_config,
)
from app.core.ports.controller_state_repository import ControllerStateRepository
from app.core.ports.device_repository import DeviceRepository
from app.core.ports.repository import SensorRepository
from app.core.domain.services.command_service import CommandService

from greengorae_control import decide

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AutoControlCycleResult:
    status: str            # OK / SKIPPED_NO_AIRCONS / SKIPPED_MISSING_READING
    aircon_count: int = 0
    commands_sent: int = 0


class AutoControlUsecase:
    def __init__(self, device_repo: DeviceRepository, sensor_repo: SensorRepository,
                 state_repo: ControllerStateRepository, command_service: CommandService,
                 config: ControlMappingConfig):
        self.device_repo = device_repo
        self.sensor_repo = sensor_repo
        self.state_repo = state_repo
        self.command_service = command_service
        self.config = config

    async def run_cycle(self, store_id: str, ambient_temperature: float) -> AutoControlCycleResult:
        awns = self.device_repo.find_aircons_with_nodes(store_id)
        if not awns:
            return AutoControlCycleResult(status="SKIPPED_NO_AIRCONS")

        # 정렬 계약: aircon.id 문자열 오름차순으로 zone/aircon 순서 고정
        awns = sorted(awns, key=lambda a: str(a.aircon.id))

        readings_by_mac = {
            rec.node_id: rec.temperature
            for rec in self.sensor_repo.get_latest_by_node().values()
            if rec.temperature is not None
        }

        try:
            control_input = build_control_input(
                awns, readings_by_mac, ambient_temperature, self.config)
        except MissingReadingError as exc:
            logger.info("auto control skip store=%s: %s", store_id, exc)
            return AutoControlCycleResult(status="SKIPPED_MISSING_READING",
                                          aircon_count=len(awns))

        # hub mac 프리패치: hub.id → hub.mac_address 맵
        hubs = self.device_repo.find_hubs_by_store(store_id)
        hubs_by_id = {str(hub.id): hub.mac_address for hub in hubs}

        # 의도적: 누락 판정 후에 상태 로드 → MissingReadingError 시 상태를 건드리지 않는다 (Phase 1A)
        state = self.state_repo.load(store_id)
        if state is None:
            state = build_initial_state(awns, self.config)

        decision = decide(control_input, state, controller_config(self.config))

        sent = await self._emit(store_id, awns, decision, hubs_by_id)
        self.state_repo.save(store_id, decision.next_state)
        return AutoControlCycleResult(status="OK", aircon_count=len(awns), commands_sent=sent)

    async def _emit(self, store_id, awns, decision, hubs_by_id: dict) -> int:
        sent = 0
        for i, awn in enumerate(awns):
            ir_node = awn.ir_node
            if ir_node is None:
                logger.warning("auto control: aircon %s ir_node 없음 — 발행 skip", awn.aircon.id)
                continue
            hub_mac = hubs_by_id.get(str(ir_node.hub_id))
            if hub_mac is None:
                logger.warning(
                    "auto control: aircon %s hub_id=%s mac 미조회 — 발행 skip",
                    awn.aircon.id, ir_node.hub_id,
                )
                continue
            on = bool(decision.commands_on[i])
            if on:
                payload = {"power": "ON", "mode": "COOL",
                           "temp": int(round(float(decision.commands_temperature[i])))}
            else:
                payload = {"power": "OFF"}
            command = Command(target=ir_node.mac_address, type="IR_SEND", payload=payload)
            try:
                await self.command_service.send_command(hub_mac, [command])
                sent += 1
            except Exception:
                logger.exception("auto control 발행 실패 store=%s aircon=%s", store_id, awn.aircon.id)
        return sent
