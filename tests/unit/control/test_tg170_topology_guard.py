"""TG-170 토폴로지 가드 (_validate_state_dimensions) — 학습 W 보존 vs 안전 재시드.

핵심 계약:
- 토폴로지 동일(1:1 shape 불변) → 학습 W **그대로 보존** + zone_order 라벨(sensor-id)·schema_version=3 정합.
- ★zone_order **값**은 절대 비교 안 함 — aircon-id alias(v2) vs sensor-id(v3) 값차이로 reseed하면
  전 매장 W 전멸(정본 위반). 이 파일이 그 지뢰를 회귀로 잠근다.
- 토폴로지 변경(aircon 구성/shape/zone수) → 콜드스타트 재시드(옳은 리셋).
"""
from __future__ import annotations

import dataclasses

import numpy as np

from greengorae_control import ControllerPhase
from greengorae_control.domain.types import DisturbanceCoeffs

from app.core.application.control.auto_control_usecase import AutoControlUsecase
from app.core.domain.services.control_mapping import ControlMappingConfig, build_initial_state
from tests.unit.control.test_control_mapping import _awn


def _cfg() -> ControlMappingConfig:
    return ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)


def _guard_uc(cfg: ControlMappingConfig) -> AutoControlUsecase:
    # _validate_state_dimensions / _cold_start_state 는 self.config·self.influence_repo(None)만 사용.
    return AutoControlUsecase(
        aircon_service=None, hub_service=None, report_service=None, state_repo=None,
        command_service=None, config=cfg, store_repo=None, override_repo=None,
    )


def _legacy_v2_state(awns, cfg, learned_gain):
    """v2 레거시 스냅샷 흉내: zone_order=aircon id(alias), 학습된 non-eye W, schema_version=2."""
    base = build_initial_state(awns, cfg)
    return dataclasses.replace(
        base,
        zone_order=[str(a.aircon.id) for a in awns],   # v2 alias (sensor-id 아님)
        prediction_gain=learned_gain,
        schema_version=2,
    )


def test_guard_preserves_learned_W_for_unchanged_1to1_store():
    """토폴로지 동일 → 학습 W 그대로, zone_order만 sensor-id로 relabel + schema_version=3."""
    cfg = _cfg()
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    learned = np.array([[0.7, 0.1], [0.2, 0.6]])  # non-eye 학습 W
    state = _legacy_v2_state(awns, cfg, learned)
    uc = _guard_uc(cfg)

    out = uc._validate_state_dimensions(state, awns, "store-1")

    # W 보존(재시드 아님): non-eye 그대로여야 함
    np.testing.assert_array_equal(out.prediction_gain, learned)
    assert out.drift.tolist() == state.drift.tolist()
    assert out.aircon_order == [str(a.aircon.id) for a in awns]
    # zone_order는 sensor-id로 relabel, schema_version 3 스탬프
    assert out.zone_order == [str(a.sensor_node.id) for a in awns]
    assert out.schema_version == 3


def test_guard_does_NOT_value_compare_zone_order():
    """★지뢰 회귀: zone_order 값이 다르지만(aircon-id vs sensor-id) 토폴로지 동일이면 PRESERVE.

    누군가 zone_order 값비교를 넣으면 여기서 W가 seed*eye로 재시드되어 실패한다.
    """
    cfg = _cfg()
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    learned = np.array([[0.9, 0.05], [0.05, 0.8]])
    state = _legacy_v2_state(awns, cfg, learned)   # zone_order=aircon id (값 다름)
    uc = _guard_uc(cfg)

    out = uc._validate_state_dimensions(state, awns, "store-1")

    # 값비교로 재시드됐다면 seed*eye(0.5*eye)가 됐을 것 — non-eye 유지로 PRESERVE 확인
    np.testing.assert_array_equal(out.prediction_gain, learned)
    assert not np.array_equal(out.prediction_gain, cfg.seed_gain * np.eye(2))


def test_guard_reseeds_on_aircon_change():
    """aircon 구성 변경(수 증가) → 콜드스타트 재시드(seed*eye, schema_version 3)."""
    cfg = _cfg()
    old_awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    learned = np.array([[0.7, 0.1], [0.2, 0.6]])
    state = _legacy_v2_state(old_awns, cfg, learned)
    new_awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB"), _awn("C", "CC:CC")]  # aircon 추가
    uc = _guard_uc(cfg)

    out = uc._validate_state_dimensions(state, new_awns, "store-1")

    assert out.prediction_gain.shape == (3, 3)
    np.testing.assert_allclose(out.prediction_gain, cfg.seed_gain * np.eye(3))
    assert out.schema_version == 3


def test_guard_reseeds_on_shape_mismatch():
    """저장 W shape가 현재 (N,M)과 불일치(=stale) → 재시드."""
    cfg = _cfg()
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    # aircon_order/zone_order는 현재와 맞지만 prediction_gain만 (3,3)로 stale
    base = build_initial_state(awns, cfg)
    stale = dataclasses.replace(base, prediction_gain=cfg.seed_gain * np.eye(3), schema_version=2)
    uc = _guard_uc(cfg)

    out = uc._validate_state_dimensions(stale, awns, "store-1")

    assert out.prediction_gain.shape == (2, 2)
    np.testing.assert_allclose(out.prediction_gain, cfg.seed_gain * np.eye(2))
    assert out.schema_version == 3


def test_guard_idempotent_on_already_v3_state():
    """이미 v3(sensor zone_order) → 그대로 반환(불필요한 relabel 없음)."""
    cfg = _cfg()
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    state = build_initial_state(awns, cfg)  # 이미 zone_order=sensor id, schema_version=3
    uc = _guard_uc(cfg)

    out = uc._validate_state_dimensions(state, awns, "store-1")

    assert out is state  # 변경 없음 → 동일 객체
    assert out.schema_version == 3


def test_guard_preserves_axis_sizes_on_relabel():
    """relabel preserve 시 drift(N)·disturbance(N)·command(M) 배열 크기 불변."""
    cfg = _cfg()
    awns = [_awn("A", "AA:AA"), _awn("B", "BB:BB")]
    learned = np.array([[0.7, 0.1], [0.2, 0.6]])
    state = _legacy_v2_state(awns, cfg, learned)
    uc = _guard_uc(cfg)

    out = uc._validate_state_dimensions(state, awns, "store-1")

    assert out.drift.shape == (2,)
    assert isinstance(out.disturbance_coeffs, DisturbanceCoeffs)
    assert out.disturbance_coeffs.ambient.shape == (2,)
    assert out.last_command.shape == (2,)
    assert out.phase == ControllerPhase.CONTROLLING
