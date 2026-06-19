# tests/unit/control/test_control_mapping.py
import numpy as np
import pytest

from app.core.domain.models.composite import AirconWithNodes
from app.core.domain.models.device import Aircon, Node
from app.core.domain.services.control_mapping import (
    ControlMappingConfig,
    MissingReadingError,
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

    ci = build_control_input(awns, readings, ambient_temperature=31.0, config=cfg)

    assert np.allclose(ci.zone_temperatures, [27.0, 25.5])
    assert ci.ambient_temperature == 31.0
    assert ci.setpoint == 26.0
    assert ci.inner_band == 1.0
    assert ci.outer_band == 2.0
    assert ci.occupied is True  # Phase 1A 고정


def test_build_control_input_raises_when_reading_missing():
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    readings = {"AA:AA": 27.0}  # B 누락
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    with pytest.raises(MissingReadingError):
        build_control_input(awns, readings, ambient_temperature=31.0, config=cfg)


def test_build_control_input_raises_when_sensor_node_absent():
    awn = AirconWithNodes(aircon=_aircon("A"), sensor_node=None, ir_node=None)
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    with pytest.raises(MissingReadingError):
        build_control_input([awn], {"AA:AA": 27.0}, ambient_temperature=31.0, config=cfg)
