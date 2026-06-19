"""순수 매핑: tempio 도메인 모델 ↔ greengorae_control 입력/상태.

domain 계층(순수) — I/O·시계·랜덤 없음. greengorae_control 타입을 구성만 한다.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from greengorae_control import ControlInput, ControllerConfig, ControllerPhase, ControllerState
from greengorae_control.domain.types import DisturbanceCoeffs, UpdateCounters

from app.core.domain.models.composite import AirconWithNodes


class MissingReadingError(Exception):
    """매장 사이클을 진행하기엔 센서 입력이 부족함 (상위 usecase가 skip)."""


@dataclass(frozen=True)
class ControlMappingConfig:
    """Phase 1A 제어 파라미터(매장 단위). Phase 2에서 control_policies로 대체."""

    setpoint: float
    inner_band: float
    outer_band: float
    seed_gain: float            # cold-start 대각 prediction_gain 초기값(℃/u)
    online_enabled: bool = True
    setback: bool = True
    max_depression: float = 3.0
    round_command: bool = True


def build_control_input(
    aircons_with_nodes: list[AirconWithNodes],
    readings_by_mac: dict[str, float],
    ambient_temperature: float,
    config: ControlMappingConfig,
) -> ControlInput:
    """에어컨 리스트 순서 = zone/aircon 순서. 각 에어컨 sensor_node mac으로 온도 매핑.

    Phase 1A: occupied=True 고정(영업시간 연동은 Phase 2). zone=aircon 1:1 가정.
    """
    temps: list[float] = []
    for awn in aircons_with_nodes:
        node = awn.sensor_node
        if node is None:
            raise MissingReadingError(f"aircon {awn.aircon.id} 에 sensor_node 없음")
        temp = readings_by_mac.get(node.mac_address)
        if temp is None:
            raise MissingReadingError(f"sensor_node {node.mac_address} 최신 온도 없음")
        temps.append(float(temp))

    return ControlInput(
        zone_temperatures=np.asarray(temps, float),
        ambient_temperature=float(ambient_temperature),
        setpoint=config.setpoint,
        inner_band=config.inner_band,
        outer_band=config.outer_band,
        occupied=True,
    )
