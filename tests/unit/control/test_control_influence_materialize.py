"""TG-158 — 구조 seed prior(aircon_zone_influence) → prediction_gain materialize 테스트.

핵심 계약:
- zone_order·aircon_order는 aircon_id 순서 유지(N==M, 스냅샷 차원 보존).
- materialize 방향 = [zone, aircon]: gain[zone_idx, aircon_idx] = w_ij.
- 대각만(w=seed_gain) influences → seed_gain*eye 정확 재현(무회귀).
- influences 없으면 seed_gain*eye 폴백.
"""
import numpy as np

from app.core.domain.models.control import AirconZoneInfluence
from app.core.domain.services.control_mapping import (
    ControlMappingConfig,
    build_initial_state,
)
from tests.unit.control.test_control_mapping import _awn


def _cfg() -> ControlMappingConfig:
    return ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)


def _diagonal_influences(awns) -> list[AirconZoneInfluence]:
    """각 aircon이 자기 zone(=자기 sensor_node)만 미는 대각 행들 (백필 결과 형태)."""
    return [
        AirconZoneInfluence(
            aircon_id=awn.aircon.id,
            sensor_node_id=awn.sensor_node.id,
            w_ij=0.5,
        )
        for awn in awns
    ]


def test_diagonal_only_influences_reproduce_seed_gain_eye():
    """무회귀(핵심): 대각만 w=0.5 → materialized gain == seed_gain*np.eye(m)."""
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB"), _awn("C", "CC:CC")]
    cfg = _cfg()

    state = build_initial_state(awns, cfg, influences=_diagonal_influences(awns))

    assert state.prediction_gain.shape == (3, 3)
    np.testing.assert_allclose(state.prediction_gain, cfg.seed_gain * np.eye(3))
    # 순서·차원 보존 (TG-170: zone_order=sensor id, aircon-행 순서 → N==M seed_gain*eye 무회귀)
    assert state.aircon_order == [str(a.aircon.id) for a in awns]
    assert state.zone_order == [str(a.sensor_node.id) for a in awns]


def test_off_diagonal_influence_lands_in_zone_aircon_cell():
    """off-diagonal 1개: aircon B(idx=1)가 zone A(idx=0)에 커플링 → gain[0, 1] = w."""
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    cfg = _cfg()

    influences = _diagonal_influences(awns) + [
        AirconZoneInfluence(
            aircon_id=awns[1].aircon.id,        # 제어축 = aircon B (col idx 1)
            sensor_node_id=awns[0].sensor_node.id,  # zone축 = A의 sensor_node (row idx 0)
            w_ij=0.2,
        )
    ]

    state = build_initial_state(awns, cfg, influences=influences)

    expected = cfg.seed_gain * np.eye(2)
    expected[0, 1] = 0.2  # [zone A, aircon B]
    np.testing.assert_allclose(state.prediction_gain, expected)


def test_empty_influences_falls_back_to_seed_gain_eye():
    """influences 빈 리스트 → seed_gain*eye 폴백."""
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    cfg = _cfg()

    state = build_initial_state(awns, cfg, influences=[])

    np.testing.assert_allclose(state.prediction_gain, cfg.seed_gain * np.eye(2))


def test_none_influences_falls_back_to_seed_gain_eye():
    """influences=None(미배선) → 기존 cold-start와 동일."""
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    cfg = _cfg()

    state = build_initial_state(awns, cfg)  # influences 인자 없음

    np.testing.assert_allclose(state.prediction_gain, cfg.seed_gain * np.eye(2))


def test_unknown_references_are_ignored():
    """현재 구성에 없는 aircon/sensor_node 참조 행은 무시(구성 변경 잔여)."""
    from uuid import uuid4

    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    cfg = _cfg()

    influences = _diagonal_influences(awns) + [
        AirconZoneInfluence(aircon_id=uuid4(), sensor_node_id=uuid4(), w_ij=9.9),
    ]

    state = build_initial_state(awns, cfg, influences=influences)

    np.testing.assert_allclose(state.prediction_gain, cfg.seed_gain * np.eye(2))


def test_partial_coverage_missing_diagonal_keeps_seed_gain():
    """부분커버리지 무회귀(review 갭 fix): influences가 non-empty여도 특정 aircon 대각 행이
    누락되면 그 aircon self-gain이 seed_gain 유지 (구 버그: base=zeros라 0으로 떨어짐).

    도달경로: 백필 후 신규 aircon 추가 / 백필시 sensor 오프라인 / sensor_node 없는 aircon.
    """
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB"), _awn("C", "CC:CC")]
    cfg = _cfg()

    # B(idx=1)의 대각 행을 의도적으로 뺀 부분 influences (A·C 대각만)
    influences = [
        AirconZoneInfluence(aircon_id=awns[0].aircon.id, sensor_node_id=awns[0].sensor_node.id, w_ij=0.5),
        AirconZoneInfluence(aircon_id=awns[2].aircon.id, sensor_node_id=awns[2].sensor_node.id, w_ij=0.5),
    ]

    state = build_initial_state(awns, cfg, influences=influences)

    # B 대각이 누락돼도 seed_gain 유지 → 전체 == seed_gain*eye (무회귀)
    assert state.prediction_gain[1, 1] == cfg.seed_gain
    np.testing.assert_allclose(state.prediction_gain, cfg.seed_gain * np.eye(3))
