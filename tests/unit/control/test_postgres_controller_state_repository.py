"""PostgresControllerStateRepository 단위 테스트 (DB 없이 실행).

FakeEngine으로 SQL 발행 패턴(append-only INSERT, ORDER BY created_at DESC LIMIT 1,
algorithm_id 바인딩)을 검증한다.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Optional
from unittest.mock import MagicMock

import pytest

from app.core.adapters.outbound.postgres_controller_state_repository import (
    PostgresControllerStateRepository,
)
from app.core.domain.services.control_mapping import ControlMappingConfig, build_initial_state
from tests.unit.control.test_control_mapping import _awn
from greengorae_control.serialization import state_to_dict


# ------------------------------------------------------------------ #
# FakeEngine 인프라                                                     #
# ------------------------------------------------------------------ #

@dataclass
class FakeRow:
    """mappings().first()가 반환하는 행 흉내."""
    data: dict

    def __getitem__(self, key: str):
        return self.data[key]


@dataclass
class FakeResult:
    row: Optional[FakeRow]

    def mappings(self) -> "FakeResult":
        return self

    def first(self) -> Optional[FakeRow]:
        return self.row


@dataclass
class FakeConn:
    """읽기/쓰기 모두 커버하는 컨텍스트-매니저 커넥션."""
    executed: list = field(default_factory=list)
    _return_row: Optional[FakeRow] = None

    def execute(self, stmt, params=None) -> FakeResult:
        sql = str(stmt)
        self.executed.append({"sql": sql, "params": params or {}})
        return FakeResult(row=self._return_row)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass


class FakeEngine:
    """engine.begin() / engine.connect() 를 모사하는 FakeEngine."""

    def __init__(self, return_row: Optional[FakeRow] = None):
        self._conn = FakeConn(_return_row=return_row)

    def begin(self):
        return self._conn

    def connect(self):
        return self._conn

    @property
    def last_executed(self) -> list:
        return self._conn.executed


# ------------------------------------------------------------------ #
# 헬퍼                                                                  #
# ------------------------------------------------------------------ #

def _make_state():
    awns = [_awn("A", "AA:AA")]
    cfg = ControlMappingConfig(setpoint=26.0, inner_band=1.0, outer_band=2.0, seed_gain=0.5)
    return build_initial_state(awns, cfg)


def _make_state_row(state):
    """load()가 반환할 행 데이터 — state 컬럼에 dict (psycopg3 JSONB 자동 파싱 시뮬)."""
    return FakeRow({"state": state_to_dict(state)})


# ------------------------------------------------------------------ #
# 테스트: save()                                                        #
# ------------------------------------------------------------------ #

class TestSave:
    def test_save_issues_insert_not_update(self):
        """save()는 INSERT를 발행하고 UPDATE를 발행하지 않아야 한다 (append-only)."""
        engine = FakeEngine()
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")
        state = _make_state()

        repo.save("store-abc", state)

        assert len(engine.last_executed) == 1
        sql = engine.last_executed[0]["sql"].upper()
        assert "INSERT" in sql
        assert "UPDATE" not in sql

    def test_save_binds_store_id_and_algorithm_id(self):
        """save() 파라미터에 store_id와 algorithm_id가 포함되어야 한다."""
        engine = FakeEngine()
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")
        state = _make_state()

        repo.save("store-xyz", state)

        params = engine.last_executed[0]["params"]
        assert params["store_id"] == "store-xyz"
        assert params["algorithm_id"] == "qp"

    def test_save_promotes_schema_version_and_phase(self):
        """save() 파라미터에 schema_version과 phase가 별도 컬럼으로 기록되어야 한다."""
        engine = FakeEngine()
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")
        state = _make_state()
        d = state_to_dict(state)

        repo.save("store-xyz", state)

        params = engine.last_executed[0]["params"]
        assert params["schema_version"] == d["schema_version"]
        assert params["phase"] == d["phase"]

    def test_save_state_param_is_json_string(self):
        """JSONB 명시 캐스트를 위해 state 파라미터는 JSON 문자열이어야 한다."""
        engine = FakeEngine()
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")
        state = _make_state()

        repo.save("store-abc", state)

        params = engine.last_executed[0]["params"]
        # json.dumps()로 직렬화된 문자열인지 확인
        state_param = params["state"]
        assert isinstance(state_param, str)
        parsed = json.loads(state_param)  # 역파싱 가능해야 함
        assert "phase" in parsed
        assert "schema_version" in parsed

    def test_save_sql_contains_cast_jsonb(self):
        """SQL에 'cast(:state as jsonb)' 패턴이 있어야 한다 (명시 JSONB 캐스트)."""
        engine = FakeEngine()
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")
        state = _make_state()

        repo.save("store-abc", state)

        sql = engine.last_executed[0]["sql"].lower()
        assert "cast(:state as jsonb)" in sql

    def test_save_uses_engine_begin(self):
        """save()는 트랜잭션(engine.begin())을 통해 실행되어야 한다."""
        engine = FakeEngine()
        original_begin = engine.begin
        begin_called = []

        def tracked_begin():
            begin_called.append(True)
            return original_begin()

        engine.begin = tracked_begin
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")
        repo.save("store-abc", _make_state())

        assert begin_called, "engine.begin()이 호출되어야 한다"


# ------------------------------------------------------------------ #
# 테스트: load()                                                        #
# ------------------------------------------------------------------ #

class TestLoad:
    def test_load_issues_select_with_order_by_created_at_desc_limit_1(self):
        """load()는 ORDER BY created_at DESC LIMIT 1 쿼리를 발행해야 한다."""
        state = _make_state()
        row = _make_state_row(state)
        engine = FakeEngine(return_row=row)
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")

        repo.load("store-abc")

        sql = engine.last_executed[0]["sql"].upper()
        assert "ORDER BY" in sql
        assert "CREATED_AT" in sql
        assert "DESC" in sql
        assert "LIMIT 1" in sql

    def test_load_binds_store_id_and_algorithm_id(self):
        """load() 파라미터에 store_id와 algorithm_id가 포함되어야 한다."""
        state = _make_state()
        row = _make_state_row(state)
        engine = FakeEngine(return_row=row)
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")

        repo.load("store-xyz")

        params = engine.last_executed[0]["params"]
        assert params["store_id"] == "store-xyz"
        assert params["algorithm_id"] == "qp"

    def test_load_returns_none_when_no_row(self):
        """행이 없으면 None을 반환해야 한다."""
        engine = FakeEngine(return_row=None)
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")

        result = repo.load("store-empty")

        assert result is None

    def test_load_returns_controller_state_when_row_exists(self):
        """행이 있으면 ControllerState 인스턴스를 반환해야 한다."""
        from greengorae_control import ControllerState
        state = _make_state()
        row = _make_state_row(state)
        engine = FakeEngine(return_row=row)
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")

        result = repo.load("store-abc")

        assert isinstance(result, ControllerState)

    def test_load_handles_jsonb_as_string(self):
        """psycopg3가 JSONB를 str로 반환하는 경우에도 파싱해야 한다."""
        from greengorae_control import ControllerState
        state = _make_state()
        d = state_to_dict(state)
        # state 컬럼을 문자열로 포장
        row = FakeRow({"state": json.dumps(d)})
        engine = FakeEngine(return_row=row)
        repo = PostgresControllerStateRepository(engine, algorithm_id="qp")

        result = repo.load("store-abc")

        assert isinstance(result, ControllerState)

    def test_algorithm_id_is_bound_at_construction(self):
        """algorithm_id는 생성 시 바인딩되고, 다른 id로 쿼리하지 않아야 한다."""
        state = _make_state()
        row = _make_state_row(state)
        engine = FakeEngine(return_row=row)
        repo = PostgresControllerStateRepository(engine, algorithm_id="pd")

        repo.load("store-abc")

        params = engine.last_executed[0]["params"]
        assert params["algorithm_id"] == "pd"
        assert params["algorithm_id"] != "qp"
