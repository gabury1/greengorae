"""BE4 — 에어컨 중복 이름 409.

aircons에는 uq_aircons_store_id_name UNIQUE 제약이 있어 같은 매장에 같은 이름을
두 번 등록하면 IntegrityError로 500이 났다. 어댑터(repo) 경계에서 도메인 예외
(DASHBOARD_AIRCON_NAME_TAKEN, 409)로 변환해야 한다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.common.dependencies import get_create_aircon_usecase, get_dashboard_admin_session
from app.common.error import AppException, DeviceErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.application.device import CreateAirconUsecase
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.services.device.aircon_service import AirconService
from app.core.ports.external.dashboard_auth import DashboardSession


def _duplicate_name_error(params) -> IntegrityError:
    return IntegrityError(
        "INSERT INTO aircons ...",
        params,
        Exception('duplicate key value violates unique constraint "uq_aircons_store_id_name"'),
    )


class FakeResult:
    def __init__(self, row=None):
        self.row = row

    def mappings(self):
        return self

    def first(self):
        return self.row


class FakeUniqueAirconSession:
    """같은 매장+이름 INSERT 2회차에 실 DB처럼 IntegrityError를 던지는 세션."""

    def __init__(self, factory: "FakeUniqueAirconSessionFactory"):
        self.factory = factory

    def execute(self, statement, params: dict[str, Any] | None = None):
        sql = " ".join(str(statement).lower().split())
        if not params:
            # SQLAlchemy Core 표현식은 값을 statement에 바인딩한다 — 별도 params
            # dict 대신 컴파일된 파라미터에서 꺼낸다(create/store_exists 전환).
            try:
                params = dict(statement.compile().params)
            except Exception:
                params = {}
        if "from stores" in sql:
            return FakeResult(row=(1,))
        if "insert into aircons" in sql:
            key = (params["store_id"], params["name"])
            if key in self.factory.inserted:
                raise _duplicate_name_error(params)
            self.factory.inserted.add(key)
            now = datetime.now(timezone.utc)
            return FakeResult(
                row={
                    "id": uuid4(),
                    "store_id": params["store_id"],
                    "zone_id": params["zone_id"],
                    "name": params["name"],
                    "brand": params["brand"],
                    "protocol": params["protocol"],
                    "model": params["model"],
                    "rated_kw": params["rated_kw"],
                    "install_location": params["install_location"],
                    "status": "ACTIVE",
                    "created_at": now,
                    "updated_at": now,
                }
            )
        raise AssertionError(f"unexpected sql: {sql}")

    def commit(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return None


class FakeUniqueAirconSessionFactory:
    def __init__(self):
        self.inserted: set[tuple[str, str]] = set()

    def __call__(self):
        return FakeUniqueAirconSession(self)


def _aircon(store_id, name: str) -> Aircon:
    """C 슬롯은 이제 만들어진 엔티티를 받는다 — 식별자·시각은 엔티티가 들고 온다."""
    return Aircon.register(
        store_id=store_id,
        name=name,
        brand="WINIA",
        protocol="TCL112AC",
        rated_kw=Decimal("2.5"),
        now=datetime.now(timezone.utc),
    )


def test_create_translates_unique_violation_to_409_app_exception():
    repo = PostgresAirconRepository(FakeUniqueAirconSessionFactory())
    store_id = uuid4()

    repo.create(_aircon(store_id, "홀 에어컨"))

    with pytest.raises(AppException) as exc_info:
        repo.create(_aircon(store_id, "홀 에어컨"))

    assert exc_info.value.error_code == DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN
    assert exc_info.value.status == 409
    assert "홀 에어컨" in exc_info.value.message


def test_create_reraises_unrelated_integrity_error():
    """다른 제약 위반(FK 등)은 그대로 전파 — 무차별 409 변환 금지."""

    class OtherViolationSessionFactory(FakeUniqueAirconSessionFactory):
        def __call__(self):
            session = FakeUniqueAirconSession(self)
            original = session.execute

            def execute(statement, params=None):
                sql = str(statement).lower()
                if "insert into aircons" in sql:
                    raise IntegrityError(
                        "INSERT INTO aircons ...",
                        params,
                        Exception('violates foreign key constraint "fk_aircons_store_id_stores"'),
                    )
                return original(statement, params)

            session.execute = execute
            return session

    repo = PostgresAirconRepository(OtherViolationSessionFactory())

    with pytest.raises(IntegrityError):
        repo.create(_aircon(uuid4(), "홀 에어컨"))


def test_create_aircon_twice_with_same_name_returns_409_envelope():
    """라우터 레벨: 같은 매장에 같은 이름 2회 POST → 409 + 머신리더블 코드 + 이름 포함 메시지."""
    # 두 저장소에 같은 팩토리를 넘기지만, 공유되는 상태는 INSERT dedup(factory.inserted)뿐이다.
    # 매장 조회는 fake가 "from stores"를 보고 무조건 존재(row=(1,))로 답하므로 팩토리 상태와 무관하다
    # — 이 테스트가 재려는 건 이름 중복 409지 매장 존재 검증이 아니라서 그렇게 뒀다.
    # STORE_NOT_FOUND 404를 재려면 이 fake로는 안 된다. 매장 부재를 표현할 수 있는 fake가 따로 필요하다.
    session_factory = FakeUniqueAirconSessionFactory()
    repo = PostgresAirconRepository(session_factory)
    store_queries = PostgresStoreQueries(session_factory)
    usecase = CreateAirconUsecase(AirconService(repo, repo, store_queries))

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api_v1_router)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id="member-1",
        email="admin@example.com",
        is_platform_admin=True,
    )
    app.dependency_overrides[get_create_aircon_usecase] = lambda: usecase
    client = TestClient(app, raise_server_exceptions=False)

    store_id = uuid4()
    payload = {"name": "홀 에어컨", "brand": "WINIA", "protocol": "TCL112AC", "rated_kw": 2.5}

    first = client.post(f"/api/v1/dashboard/stores/{store_id}/aircons", json=payload)
    second = client.post(f"/api/v1/dashboard/stores/{store_id}/aircons", json=payload)

    assert first.status_code == 200
    assert second.status_code == 409
    body = second.json()
    assert body["code"] == "DASHBOARD_AIRCON_NAME_TAKEN"
    assert "홀 에어컨" in body["message"]
