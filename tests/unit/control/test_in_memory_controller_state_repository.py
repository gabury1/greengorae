from app.core.adapters.outbound.in_memory_controller_state_repository import (
    InMemoryControllerStateRepository,
)
from app.core.domain.services.control_mapping import ControlMappingConfig, build_initial_state
from tests.unit.control.test_control_mapping import _awn


def _state():
    awns = [_awn("A", "AA:AA")]
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)
    return build_initial_state(awns, cfg)


def test_load_returns_none_when_absent():
    repo = InMemoryControllerStateRepository()
    assert repo.load("store-x") is None


def test_save_then_load_roundtrip():
    repo = InMemoryControllerStateRepository()
    state = _state()
    repo.save("store-x", state)
    loaded = repo.load("store-x")
    assert loaded is state  # 메모리 어댑터는 동일 객체 보관


def test_stores_are_isolated_by_id():
    repo = InMemoryControllerStateRepository()
    repo.save("store-x", _state())
    assert repo.load("store-y") is None
