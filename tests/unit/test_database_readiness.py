"""DB 준비 확인 경로 — `GET /api/v1/health/ready`.

로드 밸런서가 앱을 건강하다고 볼지 가르는 경로다. 앱 프로세스가 떠 있어도 DB 에 못 닿으면 503 을
낸다. DB 에는 `SELECT 1` 을 짧은 시간 제한 안에서 한 번 친다 — DB 가 응답 없이 멈춰도 이 경로는
제한 시간 안에 503 으로 끝나야 한다(헬스 체크가 쌓여 스레드 · 연결을 잡아먹지 않게).
"""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.config import Settings
from app.common.container import build_app_container
from app.common.error import AppException, InfraErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness
from app.core.application.ops import CheckDatabaseReadinessUsecase

PATH = "/api/v1/health/ready"


class _Probe:
    def __init__(self, error: Exception | None = None) -> None:
        self.error = error
        self.calls = 0

    def ping(self) -> None:
        self.calls += 1
        if self.error is not None:
            raise self.error


def _client(probe: _Probe) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(
        check_database_readiness_usecase=CheckDatabaseReadinessUsecase(probe),
    )
    return TestClient(app, raise_server_exceptions=False)


# --- 경로 ---


def test_ready_answers_200_when_the_database_answers() -> None:
    probe = _Probe()

    response = _client(probe).get(PATH)

    assert response.status_code == 200
    assert response.json() == {"status": 200, "data": {"database": "ok"}, "message": None}
    assert probe.calls == 1


def test_ready_answers_503_when_the_database_does_not() -> None:
    response = _client(_Probe(OSError("connection refused"))).get(PATH)

    assert response.status_code == 503
    assert response.json()["status"] == 503


def test_ready_needs_no_credentials() -> None:
    # 로드 밸런서는 토큰을 들고 오지 않는다. 헤더 없이 200 이어야 한다.
    response = _client(_Probe()).get(PATH, headers={})

    assert response.status_code == 200


# --- usecase ---


def test_the_usecase_turns_any_probe_failure_into_db_not_ready() -> None:
    usecase = CheckDatabaseReadinessUsecase(_Probe(TimeoutError()))

    with pytest.raises(AppException) as raised:
        usecase.execute()

    assert raised.value.error_code is InfraErrorCode.DB_NOT_READY


# --- 어댑터 ---


class _Conn:
    def __init__(self, statements: list[str], block: threading.Event | None) -> None:
        self.statements = statements
        self.block = block

    def __enter__(self):
        if self.block is not None:
            self.block.wait(5)
        return self

    def __exit__(self, *exc) -> None:
        return None

    def execute(self, statement):
        self.statements.append(str(statement))
        return None


class _Engine:
    def __init__(self, block: threading.Event | None = None) -> None:
        self.statements: list[str] = []
        self.block = block

    def connect(self) -> _Conn:
        return _Conn(self.statements, self.block)


def test_ping_bounds_the_statement_then_selects_one() -> None:
    engine = _Engine()

    PostgresSchemaReadiness(engine, ping_timeout_seconds=2).ping()

    assert len(engine.statements) == 2
    assert "set_config" in engine.statements[0]
    assert engine.statements[1].replace("\n", " ").startswith("SELECT 1")


def test_ping_gives_up_within_its_timeout_when_the_database_hangs() -> None:
    release = threading.Event()
    readiness = PostgresSchemaReadiness(_Engine(block=release), ping_timeout_seconds=0.2)

    started = time.monotonic()
    with pytest.raises(TimeoutError):
        readiness.ping()
    elapsed = time.monotonic() - started
    release.set()

    assert elapsed < 1.0


def test_a_hung_ping_does_not_pile_up_threads() -> None:
    # 매달린 확인이 끝나지 않은 동안 오는 확인은 새 연결을 열지 않고 제한 시간에 실패한다.
    release = threading.Event()
    engine = _Engine(block=release)
    readiness = PostgresSchemaReadiness(engine, ping_timeout_seconds=0.1)

    for _ in range(3):
        with pytest.raises(TimeoutError):
            readiness.ping()
    alive = [t for t in threading.enumerate() if t.name == "db-ping" and t.is_alive()]
    release.set()

    assert len(alive) == 1
    assert alive[0].daemon


def test_a_driver_error_comes_back_from_the_ping() -> None:
    class _Broken:
        def connect(self):
            raise OSError("connection refused")

    with pytest.raises(OSError):
        PostgresSchemaReadiness(_Broken(), ping_timeout_seconds=1).ping()


# --- 조립 ---


def test_the_container_wires_the_probe_with_the_configured_timeout(monkeypatch) -> None:
    monkeypatch.setattr(PostgresSchemaReadiness, "verify_ready", lambda self: None)
    assert Settings().readiness_timeout_seconds == 2.0

    container = build_app_container(
        Settings(
            database_url="postgresql+psycopg://u:p@localhost:5432/db",
            invite_code_hash_secret="test-invite-secret",
            jwt_secret_key="test-jwt-secret",
            readiness_timeout_seconds=1.5,
        )
    )

    probe = container.check_database_readiness_usecase.database_readiness
    assert probe is container.schema_readiness
    assert probe.ping_timeout_seconds == 1.5
