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


def _sensor_node(mac: str, setpoint_offset: float = 0.0) -> Node:
    from datetime import datetime, timezone
    from uuid import uuid4

    now = datetime.now(timezone.utc)
    return Node(
        id=uuid4(), hub_id=uuid4(), mac_address=mac, node_type="SENSOR_NODE",
        firmware_version="1.0", status="ONLINE", created_at=now, updated_at=now,
        setpoint_offset=setpoint_offset,
    )


def _awn(name: str, mac: str, setpoint_offset: float = 0.0) -> AirconWithNodes:
    return AirconWithNodes(
        aircon=_aircon(name),
        sensor_node=_sensor_node(mac, setpoint_offset),
        ir_node=None,
    )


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


def test_build_control_input_applies_per_node_setpoint_offset():
    # TG-159: 존(센서)별 setpoint = base + node.setpoint_offset. A=0, B=-1.5.
    awns = [_awn("A", "AA:AA", setpoint_offset=0.0), _awn("B", "BB:BB", setpoint_offset=-1.5)]
    readings = {"AA:AA": 27.0, "BB:BB": 25.5}
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    ci = build_control_input(awns, readings, ambient_temperature=31.0, config=cfg,
                             occupied=True, setpoint=26.0)

    # 오프셋이 하나라도 있으면 (N,) 벡터 주입
    assert np.allclose(np.asarray(ci.setpoint), [26.0, 24.5])
    # 파생 밴드도 존별 절대경계 벡터 = setpoint_j + 밴드폭
    assert np.allclose(np.asarray(ci.inner_band), [27.0, 25.5])
    assert np.allclose(np.asarray(ci.outer_band), [28.0, 26.5])
    assert np.allclose(ci.zone_temperatures, [27.0, 25.5])


def test_build_control_input_zero_offsets_stays_scalar():
    # 오프셋 전부 0 → 스칼라 fast-path (배포경로 bit-identical 무회귀)
    awns = [_awn("A", "AA:AA", setpoint_offset=0.0), _awn("B", "BB:BB", setpoint_offset=0.0)]
    readings = {"AA:AA": 27.0, "BB:BB": 25.5}
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    ci = build_control_input(awns, readings, ambient_temperature=31.0, config=cfg,
                             occupied=True, setpoint=26.0)

    assert ci.setpoint == 26.0
    assert ci.inner_band == 27.0
    assert ci.outer_band == 28.0
    assert not isinstance(ci.setpoint, np.ndarray)


def test_build_control_input_offset_layers_on_resolved_base():
    # base(store resolve)가 config.setpoint와 다를 때도 offset은 그 base 위에 얹힌다.
    awns = [_awn("A", "AA:AA", setpoint_offset=1.0), _awn("B", "BB:BB", setpoint_offset=0.0)]
    readings = {"AA:AA": 27.0, "BB:BB": 25.5}
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)

    ci = build_control_input(awns, readings, ambient_temperature=31.0, config=cfg,
                             occupied=True, setpoint=24.0)  # store resolve base=24

    assert np.allclose(np.asarray(ci.setpoint), [25.0, 24.0])
    assert np.allclose(np.asarray(ci.inner_band), [26.0, 25.0])


def test_controller_config_probe_command_gain_matches_droop():
    """★프로빙 W 단위 정합: probe_command_gain 은 droop(command_gain)과 같아야 한다.

    probe cmd_vec 는 ℃ depression 을 담으므로 Δu=depression/probe_command_gain.
    라이브러리 기본 1.0을 그대로 두면 ℃를 u로 오인해 학습 W가 droop배(~33%) 과소식별된다.
    """
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)
    cc = _mapping_to_controller_config(cfg)

    assert cc.probe_command_gain == cfg.command_gain
    assert cc.command_gain == cfg.command_gain
    assert cc.probe_command_gain != 1.0  # 옛 버그값(단위 미스칼) 회귀 방지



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
    # TG-170: zone_order=sensor_node id (aircon-행 순서). N==M이라 prediction_gain은 여전히 seed*eye.
    assert state.zone_order == [str(awns[0].sensor_node.id), str(awns[1].sensor_node.id)]
    assert state.prediction_gain.shape == (2, 2)
    np.testing.assert_allclose(state.prediction_gain, 0.5 * np.eye(2))
    assert state.previous_temperatures is None
    assert state.last_command.shape == (2,)
    assert state.actuator_latch == [False, False]
    assert state.schema_version == 3  # TG-170: shape 계약 신호로 3 스탬프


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


def test_per_zone_offset_control_input_accepted_by_decide():
    """TG-159 end-to-end: 존별 오프셋 (N,) 벡터 setpoint/band가 decide()를 그대로 통과한다.

    greengorae-control ≥v0.2.0 의 벡터 setpoint 소비 + N==M center 정합을 실제 실행으로 검증.
    """
    from greengorae_control import decide
    from app.core.domain.services.control_mapping import build_control_input, build_initial_state

    awns = [_awn("A", "AA:AA", setpoint_offset=0.0), _awn("B", "BB:BB", setpoint_offset=-1.0)]
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)
    state = build_initial_state(awns, cfg)
    config = _mapping_to_controller_config(cfg)
    ci = build_control_input(awns, {"AA:AA": 29.0, "BB:BB": 29.0}, 31.0, cfg,
                             occupied=True, setpoint=26.0)

    # 벡터 setpoint가 주입됐는지 확인 후 decide 통과
    assert np.allclose(np.asarray(ci.setpoint), [26.0, 25.0])
    decision = decide(ci, state, config)

    assert decision.commands_on.shape == (2,)
    assert decision.commands_temperature.shape == (2,)
    assert decision.next_state.aircon_order == state.aircon_order


def test_per_zone_offset_probing_track_accepted_by_decide():
    """TG-159 회귀가드: PROBING 경로도 벡터 offset setpoint를 크래시 없이 소비한다.

    probe 트랙(auto_control_usecase.py:175 build_control_input(occupied=False, setpoint 미전달))이
    비0 오프셋을 실으면 decide(phase=PROBING)가 _zone_to_aircon로 (N,) setpoint를 소비한다.
    현재 v0.2.0에서 무크래시임을 잠가, 향후 라이브러리 bump가 이 경로를 조용히 깨는 걸 막는다.
    """
    import dataclasses

    from greengorae_control import decide
    from greengorae_control.domain.types import ControllerPhase, ProbeProgress
    from app.core.domain.services.control_mapping import build_control_input, build_initial_state

    awns = [_awn("A", "AA:AA", setpoint_offset=0.0), _awn("B", "BB:BB", setpoint_offset=-1.5)]
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)
    config = _mapping_to_controller_config(cfg)
    # probe 트랙과 동일: occupied=False, setpoint 미전달(base=config.setpoint) → 오프셋만 벡터화
    ci = build_control_input(awns, {"AA:AA": 29.0, "BB:BB": 29.0}, 31.0, cfg, occupied=False)
    assert np.allclose(np.asarray(ci.setpoint), [26.0, 24.5])  # 비0 오프셋 → 벡터

    # usecase 진입엣지와 동일하게 PROBING + ProbeProgress 주입
    state = dataclasses.replace(
        build_initial_state(awns, cfg),
        phase=ControllerPhase.PROBING,
        probe_progress=ProbeProgress(
            step_index=0, cycles_in_step=0,
            trace=[], collected_steps=[], collected_decay=[],
        ),
    )

    decision = decide(ci, state, config)  # 크래시 없이 통과해야 함

    assert decision.commands_on.shape == (2,)
    assert decision.next_state.phase in (ControllerPhase.PROBING, ControllerPhase.CONTROLLING)
