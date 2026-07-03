# tests/unit/control/test_control_mapping.py
import numpy as np
import pytest

from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.models.device import Aircon, Node
from app.core.domain.services.control_mapping import (
    ControlMappingConfig,
    MissingReadingError,
    _mapping_to_controller_config,
    build_control_input,
)


def _aircon(name: str) -> Aircon:
    from datetime import datetime, timezone
    from uuid import uuid4

    now = datetime.now(timezone.utc)
    return Aircon(
        id=uuid4(), store_id=uuid4(), name=name, brand="samsung",
        protocol="samsung_ac", status="ACTIVE", created_at=now, updated_at=now,
    )


def _sensor_node(mac: str) -> Node:
    from datetime import datetime, timezone
    from uuid import uuid4

    now = datetime.now(timezone.utc)
    return Node(
        id=uuid4(), hub_id=uuid4(), mac_address=mac, node_type="SENSOR_NODE",
        firmware_version="1.0", status="ONLINE", created_at=now, updated_at=now,
    )


def _awn(name: str, mac: str) -> AirconWithNodes:
    return AirconWithNodes(aircon=_aircon(name), sensor_node=_sensor_node(mac), ir_node=None)


def test_build_control_input_orders_zones_by_aircon_list_order():
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    readings = {"AA:AA": 27.0, "BB:BB": 25.5}
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    ci = build_control_input(awns, readings, ambient_temperature=31.0, config=cfg, occupied=True)

    assert np.allclose(ci.zone_temperatures, [27.0, 25.5])
    assert ci.ambient_temperature == 31.0
    assert ci.setpoint == 26.0
    # 라이브러리 계약: inner/outer는 절대 경계온도(T_in/T_out) = setpoint + 밴드폭.
    # 상대폭(1.0)을 그대로 넣으면 제어 폭주 → 16℃ 발행 사고 (2026-07-03 라이브 실증).
    assert ci.inner_band == 27.0
    assert ci.outer_band == 28.0
    assert ci.occupied is True


def test_build_control_input_raises_when_reading_missing():
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    readings = {"AA:AA": 27.0}  # B 누락
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    with pytest.raises(MissingReadingError):
        build_control_input(awns, readings, ambient_temperature=31.0, config=cfg, occupied=True)


def test_build_control_input_raises_when_sensor_node_absent():
    awn = AirconWithNodes(aircon=_aircon("A"), sensor_node=None, ir_node=None)
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    with pytest.raises(MissingReadingError):
        build_control_input([awn], {"AA:AA": 27.0}, ambient_temperature=31.0, config=cfg, occupied=True)


def test_build_initial_state_seeds_diagonal_gain_and_orders():
    from greengorae_control import ControllerPhase
    from app.core.domain.services.control_mapping import build_initial_state

    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    state = build_initial_state(awns, cfg)

    assert state.phase == ControllerPhase.CONTROLLING
    assert state.aircon_order == [str(awns[0].aircon.id), str(awns[1].aircon.id)]
    assert state.zone_order == [str(awns[0].aircon.id), str(awns[1].aircon.id)]
    assert state.prediction_gain.shape == (2, 2)
    np.testing.assert_allclose(state.prediction_gain, 0.5 * np.eye(2))
    assert state.previous_temperatures is None
    assert state.last_command.shape == (2,)
    assert state.actuator_latch == [False, False]
    assert state.schema_version == 2  # P3-9: 라이브러리 기본값(2) 따름


def test_build_initial_state_is_accepted_by_decide():
    """빌더 산출 state가 실제 decide()에 그대로 들어가 동작하는지(계약 정합)."""
    from greengorae_control import decide
    from app.core.domain.services.control_mapping import build_control_input, build_initial_state

    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)
    state = build_initial_state(awns, cfg)
    config = _mapping_to_controller_config(cfg)  # Task 3 Step 3에서 추가하는 헬퍼
    ci = build_control_input(awns, {"AA:AA": 29.0, "BB:BB": 29.0}, 31.0, cfg, occupied=True)

    decision = decide(ci, state, config)

    assert decision.commands_on.shape == (2,)
    assert decision.commands_temperature.shape == (2,)
    assert decision.next_state.aircon_order == state.aircon_order
