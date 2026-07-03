"""PostgresControllerStateRepository 실 DB 통합 테스트.

로컬 Postgres(compose)가 떠 있을 때만 실행되고, 없으면 skip된다.
Alembic head까지 마이그레이션이 적용되어 있어야 한다.

검증 시나리오:
  ① 같은 (store, algo)로 save 2회 → load가 최신 반환
  ② 행 2개 존재(append-only)
  ③ ControllerState round-trip 동치(numpy np.allclose)
  ④ 빈 상태 load = None
  ⑤ 다른 algorithm_id 격리
"""
from __future__ import annotations

from dataclasses import replace
from uuid import UUID

import numpy as np
import pytest
from sqlalchemy import create_engine, text

from app.core.adapters.outbound.postgres_controller_state_repository import (
    PostgresControllerStateRepository,
)
from app.core.domain.services.control_mapping import ControlMappingConfig, build_initial_state
from greengorae_control.domain.types import ControllerPhase

from tests.unit.control.test_control_mapping import _awn

DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

# 통합 테스트 전용 고정 UUID — 충돌 없이 cleanup 가능
STORE_ID = UUID("019700ff-0000-7000-8000-0000000000e1")


def _make_engine():
    engine = create_engine(DB_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))
    except Exception:
        pytest.skip("local postgres unavailable")
    return engine


def _ensure_store(engine) -> None:
    """통합 테스트용 매장 행이 없으면 삽입 (stores FK 만족)."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                INSERT INTO stores (id, name, address, region, store_type, status)
                VALUES (:id, 'CS통합테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                ON CONFLICT (id) DO NOTHING
                """
            ),
            {"id": str(STORE_ID)},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "DELETE FROM controller_state_snapshots WHERE store_id = cast(:id as uuid)"
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text("DELETE FROM stores WHERE id = cast(:id as uuid)"),
            {"id": str(STORE_ID)},
        )


def _count_snapshots(engine) -> int:
    with engine.connect() as conn:
        return conn.execute(
            text(
                "SELECT count(*) FROM controller_state_snapshots WHERE store_id = cast(:id as uuid)"
            ),
            {"id": str(STORE_ID)},
        ).scalar()


def _make_state(n_aircons: int = 1):
    awns = [_awn(chr(65 + i), f"AA:A{i}") for i in range(n_aircons)]
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)
    return build_initial_state(awns, cfg)


# ------------------------------------------------------------------ #
# Fixture                                                              #
# ------------------------------------------------------------------ #

@pytest.fixture()
def engine():
    engine = _make_engine()
    _cleanup(engine)
    _ensure_store(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


# ------------------------------------------------------------------ #
# 시나리오 ① + ② : save 2회 → load 최신 반환 + append-only            #
# ------------------------------------------------------------------ #

def test_save_twice_load_returns_latest_and_two_rows_exist(engine):
    """①: save 2회 후 load는 최신 반환. ②: 행이 2개 존재(append-only 검증)."""
    repo = PostgresControllerStateRepository(engine, algorithm_id="qp")
    store_id = str(STORE_ID)

    state1 = _make_state(1)
    state2 = _make_state(2)  # 에어컨 2개 — aircon_order 길이로 식별

    repo.save(store_id, state1)
    repo.save(store_id, state2)

    # ① load가 최신(state2) 반환
    loaded = repo.load(store_id)
    assert loaded is not None
    assert len(loaded.aircon_order) == 2  # state2 = 에어컨 2개

    # ② 행이 2개 존재 (UPDATE가 아니라 INSERT 2회)
    count = _count_snapshots(engine)
    assert count == 2


# ------------------------------------------------------------------ #
# 시나리오 ③ : ControllerState round-trip 동치                         #
# ------------------------------------------------------------------ #

def test_round_trip_controller_state(engine):
    """③: save 후 load한 ControllerState가 원본과 동치여야 한다."""
    repo = PostgresControllerStateRepository(engine, algorithm_id="qp")
    store_id = str(STORE_ID)

    original = _make_state(2)
    repo.save(store_id, original)
    restored = repo.load(store_id)

    assert restored is not None

    # phase
    assert restored.phase == original.phase

    # aircon_order, zone_order (str 리스트)
    assert restored.aircon_order == original.aircon_order
    assert restored.zone_order == original.zone_order

    # numpy 배열 — np.allclose
    assert np.allclose(restored.prediction_gain, original.prediction_gain)
    assert np.allclose(restored.drift, original.drift)
    assert np.allclose(restored.last_command, original.last_command)
    assert np.allclose(restored.command_hysteresis, original.command_hysteresis)

    # actuator_latch (bool list)
    assert list(restored.actuator_latch) == list(original.actuator_latch)

    # update_counters
    assert restored.update_counters.applied == original.update_counters.applied
    assert restored.update_counters.skipped == original.update_counters.skipped

    # schema_version
    assert restored.schema_version == original.schema_version


# ------------------------------------------------------------------ #
# 시나리오 ④ : 빈 상태 load = None                                    #
# ------------------------------------------------------------------ #

def test_load_returns_none_when_no_snapshots(engine):
    """④: 저장 전 load는 None 반환."""
    repo = PostgresControllerStateRepository(engine, algorithm_id="qp")
    result = repo.load(str(STORE_ID))
    assert result is None


# ------------------------------------------------------------------ #
# 시나리오 ⑤ : algorithm_id 격리                                       #
# ------------------------------------------------------------------ #

def test_algorithm_id_isolation(engine):
    """⑤: 다른 algorithm_id로 저장한 스냅샷은 로드되지 않아야 한다."""
    repo_qp = PostgresControllerStateRepository(engine, algorithm_id="qp")
    repo_pd = PostgresControllerStateRepository(engine, algorithm_id="pd")
    store_id = str(STORE_ID)

    state_qp = _make_state(1)
    repo_qp.save(store_id, state_qp)

    # pd로 load — qp 스냅샷이 반환되면 안 됨
    result = repo_pd.load(store_id)
    assert result is None

    # qp로 load — 자신이 저장한 것은 반환
    result_qp = repo_qp.load(store_id)
    assert result_qp is not None


# ------------------------------------------------------------------ #
# A7 회귀 : 소문자 phase value가 CHECK 제약을 통과해야 한다              #
# ------------------------------------------------------------------ #

@pytest.mark.parametrize("phase", list(ControllerPhase))
def test_lowercase_phase_value_passes_check_constraint(engine, phase):
    """A7: ControllerPhase.value는 소문자('probing'/'identified'/'controlling').

    greengorae_control.serialization.state_to_dict가 state.phase.value(소문자)를 그대로 INSERT하므로
    controller_state_snapshots.phase의 CHECK 제약도 소문자여야 한다.
    대문자 CHECK였던 시절엔 콜드스타트 첫 save부터 CheckViolation으로 100% 실패했다.
    모든 phase 값에 대해 save가 성공하고 round-trip으로 phase가 보존돼야 한다.
    """
    repo = PostgresControllerStateRepository(engine, algorithm_id="qp")
    store_id = str(STORE_ID)

    state = replace(_make_state(1), phase=phase)
    # 픽스 전(대문자 CHECK)에는 여기서 CheckViolation(IntegrityError)이 난다.
    repo.save(store_id, state)

    loaded = repo.load(store_id)
    assert loaded is not None
    assert loaded.phase is phase
    assert loaded.phase.value == phase.value
