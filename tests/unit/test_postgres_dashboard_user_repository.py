from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.exc import IntegrityError

from app.common.error import AppException, MemberErrorCode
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


class FakeSession:
    """`write_tx()`가 여는 `Session` 자리를 채우는 가짜 — `.execute()`/`.commit()`/
    context manager 프로토콜만 흉내 낸다(실 세션 기능은 이 테스트에 필요 없다)."""

    def __init__(self, session_factory: FakeSessionFactory):
        self.session_factory = session_factory

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        sql = str(statement)
        self.session_factory.calls.append((sql, params or {}))
        lowered = sql.lower()
        if "pg_advisory_xact_lock" in lowered:
            return FakeResult()
        if "insert into memberships" in lowered:
            raise IntegrityError("insert membership", params, Exception("race"))
        if lowered.lstrip().startswith("select"):
            return FakeResult(self.session_factory.rows.pop(0) if self.session_factory.rows else None)
        return FakeResult()

    def commit(self) -> None:
        # write_tx()가 정상 종료 시 부르는 커밋 — 이 테스트는 예외 경로만 exercise하므로
        # 호출되지 않지만, 성공 경로를 도는 다른 테스트가 생겨도 죽지 않게 인터페이스를 채운다.
        pass

    def __enter__(self) -> FakeSession:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeSessionFactory:
    """`sessionmaker[Session]` 자리를 채우는 가짜 — 호출하면 `FakeSession`을 연다."""

    def __init__(self):
        self.rows = [
            None,
            {"status": "active", "withdrawn_at": None},
            {"status": "ACTIVE"},
            None,
            None,
        ]
        self.calls: list[tuple[str, dict[str, Any]]] = []

    def __call__(self) -> FakeSession:
        return FakeSession(self)


def test_create_user_membership_integrity_error_is_not_misclassified_as_email_taken():
    # create_user는 user 어댑터가 열어둔 session을 membership_helpers 공유 모듈의 함수에 넘겨
    # 원자적으로 합성한다 — membership INSERT의 IntegrityError는 그 경로에서 발생한다.
    # 저장소는 member 도메인 코드(MemberErrorCode)를 실은 AppException을 직접 던진다
    # (HTTP로의 실제 번역은 여전히 error_handler 몫).
    repo = PostgresAdminUserRepository(FakeSessionFactory())

    with pytest.raises(AppException) as exc_info:
        repo.create_user(
            email="new@example.com",
            name="New User",
            phone=None,
            is_platform_admin=False,
            membership=DashboardInitialMembership(store_id=STORE_ID, store_role="staff"),
        )

    assert exc_info.value.error_code == MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT
    assert "pg_advisory_xact_lock" in repo.session_factory.calls[0][0]
