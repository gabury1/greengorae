"""health_router 의 wire 스냅샷 — 로드 밸런서 헬스 체크가 보는 바이트."""

from __future__ import annotations

from app.common.dependencies import get_check_database_readiness_usecase
from app.common.error import AppException, InfraErrorCode
from app.core.application.ops.result.database_readiness_result import DatabaseReadinessResult

from tests.wire.conftest import assert_wire, stub


def test_wire_health_ready(wire_app, client):
    stub(wire_app, get_check_database_readiness_usecase, DatabaseReadinessResult())

    response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert_wire("health_ready", response)


def test_wire_health_ready_database_unreachable(wire_app, client):
    stub(wire_app, get_check_database_readiness_usecase, raises=AppException(InfraErrorCode.DB_NOT_READY))

    response = client.get("/api/v1/health/ready")

    assert response.status_code == 503
    assert_wire("health_ready_database_unreachable", response, status_code=503)
