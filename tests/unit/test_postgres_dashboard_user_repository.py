from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.persistence.postgres_admin_user_repository import (
    PostgresAdminUserRepository,
)
from app.core.ports.repositories.admin_repository import DashboardInitialMembership


STORE_ID = UUID("33333333-3333-7333-8333-333333333333")


class FakeResult:
    def __init__(self, row: dict[str, Any] | None = None):
        self.row = row

    def mappings(self) -> FakeResult:
        return self

    def first(self) -> dict[str, Any] | None:
        return self.row


class FakeConnection:
    def __init__(self, engine: FakeEngine):
        self.engine = engine

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        sql = str(statement)
        self.engine.calls.append((sql, params or {}))
        lowered = sql.lower()
        if "pg_advisory_xact_lock" in lowered:
            return FakeResult()
        if "insert into memberships" in lowered:
            raise IntegrityError("insert membership", params, Exception("race"))
        if lowered.lstrip().startswith("select"):
            return FakeResult(self.engine.rows.pop(0) if self.engine.rows else None)
        return FakeResult()

    def __enter__(self) -> FakeConnection:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeEngine:
    def __init__(self):
        self.rows = [
            None,
            {"status": "active", "withdrawn_at": None},
            {"status": "ACTIVE"},
            None,
            None,
        ]
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def begin(self) -> FakeConnection:
        return FakeConnection(self)


def test_create_user_membership_integrity_error_is_not_misclassified_as_email_taken():
    # create_user는 user 어댑터가 열어둔 conn을 membership_helpers 공유 모듈의 함수에 넘겨
    # 원자적으로 합성한다 — membership INSERT의 IntegrityError는 그 경로에서 발생한다.
    # 저장소는 채널 코드(DashboardErrorCode)를 실은 AppException을 직접 던진다 — 이 회원/
    # 멤버십 포트의 유일한 소비자가 대시보드라 여기서 채널 코드를 실어도 번역 지점이 흩어지지
    # 않는다(HTTP로의 실제 번역은 여전히 error_handler 몫).
    repo = PostgresAdminUserRepository(FakeEngine())

    with pytest.raises(AppException) as exc_info:
        repo.create_user(
            email="new@example.com",
            name="New User",
            phone=None,
            is_platform_admin=False,
            membership=DashboardInitialMembership(store_id=STORE_ID, store_role="staff"),
        )

    assert exc_info.value.error_code == DashboardErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT
    assert "pg_advisory_xact_lock" in repo.engine.calls[0][0]
