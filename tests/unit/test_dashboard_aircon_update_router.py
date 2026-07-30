from datetime import datetime, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError

from app.common.dependencies import get_dashboard_admin_session, get_update_aircon_usecase
from app.common.error import AppException, DeviceErrorCode
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.adapters.inbound.dto.dashboard_request import UpdateAirconRequest
from app.core.adapters.outbound.persistence.postgres_device_repository import PostgresDeviceRepository
from app.core.application.device import UpdateAirconUsecase
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.services.device.aircon_service import AirconService
from app.core.ports.external.dashboard_auth import DashboardSession
from tests.conftest import FakeDeviceRepository, FakeStoreRepository


class TestUpdateAirconRequestValidation:
    def test_partial_name_only_ok(self):
        req = UpdateAirconRequest(name="새 이름")
        assert req.model_dump(exclude_unset=True) == {"name": "새 이름"}

    def test_clear_model_with_explicit_null_ok(self):
        req = UpdateAirconRequest(model=None, install_location=None)
        assert req.model_dump(exclude_unset=True) == {"model": None, "install_location": None}

    def test_empty_patch_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest()

    def test_name_explicit_null_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(name=None)

    def test_brand_explicit_null_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(brand=None)

    # -- Fix 2: 입력 하드닝 (codex High) --

    def test_whitespace_only_name_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(name="   ")

    def test_whitespace_only_brand_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(brand="   ")

    def test_name_too_long_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(name="가" * 101)

    def test_name_max_length_boundary_ok(self):
        req = UpdateAirconRequest(name="가" * 100)
        assert req.name == "가" * 100

    def test_brand_too_long_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(brand="a" * 101)

    def test_name_control_char_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(name="홀 A\x00")

    def test_name_newline_control_char_rejected(self):
        """로그 인젝션 방지: 409 detail에 필드값이 echo되므로 개행/제어문자 차단."""
        with pytest.raises(ValidationError):
            UpdateAirconRequest(name="홀 A\n탈취시도")

    def test_name_del_control_char_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(name="홀 A\x7f")

    def test_name_stripped(self):
        req = UpdateAirconRequest(name="  홀 A  ")
        assert req.name == "홀 A"

    def test_brand_stripped(self):
        req = UpdateAirconRequest(brand="  WINIA  ")
        assert req.brand == "WINIA"

    def test_model_whitespace_only_becomes_none_but_provided(self):
        req = UpdateAirconRequest(model="  ")
        assert req.model_dump(exclude_unset=True) == {"model": None}

    def test_install_location_whitespace_only_becomes_none_but_provided(self):
        req = UpdateAirconRequest(install_location="  ")
        assert req.model_dump(exclude_unset=True) == {"install_location": None}

    def test_model_stripped(self):
        req = UpdateAirconRequest(model="  AP-2024  ")
        assert req.model_dump(exclude_unset=True) == {"model": "AP-2024"}

    def test_install_location_stripped(self):
        req = UpdateAirconRequest(install_location="  홀 남측  ")
        assert req.model_dump(exclude_unset=True) == {"install_location": "홀 남측"}

    def test_model_too_long_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(model="a" * 201)

    def test_install_location_too_long_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(install_location="a" * 201)

    def test_model_max_length_boundary_ok(self):
        req = UpdateAirconRequest(model="a" * 200)
        assert req.model_dump(exclude_unset=True) == {"model": "a" * 200}

    # -- Fix 3: 미허용 필드 거부 (codex Medium) --

    def test_unknown_field_rejected(self):
        with pytest.raises(ValidationError):
            UpdateAirconRequest(name="A", protocol="OTHER")


def _dup_name_error(params) -> IntegrityError:
    return IntegrityError(
        "UPDATE aircons ...",
        params,
        Exception('duplicate key value violates unique constraint "uq_aircons_store_id_name"'),
    )


class _FakeSession:
    def __init__(self, behavior):
        self.behavior = behavior

    def execute(self, statement, params=None):
        return self.behavior(str(statement).lower(), params or {})

    def commit(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _FakeSessionFactory:
    def __init__(self, behavior):
        self.behavior = behavior

    def __call__(self):
        return _FakeSession(self.behavior)


class TestPostgresUpdateAirconConflict:
    def test_duplicate_name_update_raises_409(self):
        store_id = uuid4()
        aircon_id = uuid4()

        def behavior(sql, params):
            if "update aircons" in sql:
                raise _dup_name_error(params)
            raise AssertionError(f"unexpected sql: {sql}")

        repo = PostgresDeviceRepository(_FakeSessionFactory(behavior))
        with pytest.raises(AppException) as exc:
            repo.update_aircon(store_id, aircon_id, {"name": "중복이름"})
        assert exc.value.error_code == DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN


class _FakeResult:
    def __init__(self, row=None):
        self.row = row

    def mappings(self):
        return self

    def first(self):
        return self.row


class _CapturingSession:
    """실행된 (sql, params)를 기록하고 지정된 row를 돌려주는 세션."""

    def __init__(self, factory: "_CapturingSessionFactory"):
        self.factory = factory

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        if params is None:
            # Core update() 표현식은 값을 statement에 바인딩한다 — 별도 params
            # dict 대신 컴파일된 파라미터에서 꺼낸다(동적 f-string → Core 전환).
            try:
                params = dict(statement.compile().params)
            except Exception:
                params = {}
        self.factory.executed.append((sql, params))
        return _FakeResult(row=self.factory.row)

    def commit(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _CapturingSessionFactory:
    def __init__(self, row=None):
        self.row = row
        self.executed: list[tuple[str, dict]] = []

    def __call__(self):
        return _CapturingSession(self)


class TestPostgresUpdateAirconDynamicSet:
    def test_partial_update_builds_dynamic_set_and_maps_returning_row(self):
        aircon_id = uuid4()
        store_id = uuid4()
        now = datetime.now(timezone.utc)
        row = {
            "id": aircon_id,
            "store_id": store_id,
            "name": "새이름",
            "brand": "WINIA",
            "protocol": "TCL112AC",
            "model": None,
            "rated_kw": Decimal("2.5"),
            "install_location": "홀 안쪽",
            "status": "ACTIVE",
            "created_at": now,
            "updated_at": now,
        }
        engine = _CapturingSessionFactory(row=row)
        repo = PostgresDeviceRepository(engine)

        result = repo.update_aircon(store_id, aircon_id, {"name": "새이름", "model": None})

        # 실행된 UPDATE는 정확히 1개
        assert len(engine.executed) == 1
        sql, params = engine.executed[0]

        # SET 절: 전달한 컬럼 + updated_at만 assign된다 (Core update().values())
        assert "UPDATE aircons SET" in sql
        assert "name=:name" in sql
        assert "model=:model" in sql
        assert "updated_at=now()" in sql
        # 생략된 키는 SET에 assign되지 않는다 (RETURNING 컬럼 목록엔 등장하므로 assign 형태로 확인)
        assert "brand=:brand" not in sql
        assert "install_location=:install_location" not in sql
        assert "RETURNING" in sql

        # WHERE 절: id와 store_id 둘 다로 스코핑 (원자적 소유권 경계 — TOCTOU 방지)
        assert "aircons.id" in sql
        assert "aircons.store_id" in sql

        # 파라미터: 전달값(None 클리어 포함)과 스코핑 UUID가 바인딩된다
        assert params["name"] == "새이름"
        assert params["model"] is None
        assert aircon_id in params.values()
        assert store_id in params.values()

        # RETURNING row → _aircon 매핑 검증
        assert isinstance(result, Aircon)
        assert result.id == aircon_id
        assert result.store_id == store_id
        assert result.name == "새이름"
        assert result.brand == "WINIA"
        assert result.model is None
        assert result.rated_kw == Decimal("2.5")
        assert result.install_location == "홀 안쪽"
        assert result.status == "ACTIVE"

    def test_no_row_returned_raises_404_not_500(self):
        """codex P2 회귀: 사전검증과 UPDATE 사이에 행이 삭제되면(TOCTOU)
        RETURNING이 빈 결과 → _aircon(None) TypeError 500 대신 AIRCON_NOT_FOUND 404."""
        store_id = uuid4()
        aircon_id = uuid4()
        engine = _CapturingSessionFactory(row=None)
        repo = PostgresDeviceRepository(engine)

        with pytest.raises(AppException) as exc:
            repo.update_aircon(store_id, aircon_id, {"name": "이름"})
        assert exc.value.error_code == DeviceErrorCode.AIRCON_NOT_FOUND

    def test_unrelated_integrity_error_is_reraised_not_409(self):
        """FK 등 다른 제약 위반은 AppException으로 변환하지 않고 그대로 전파한다."""
        store_id = uuid4()
        aircon_id = uuid4()

        def behavior(sql, params):
            if "update aircons" in sql:
                raise IntegrityError(
                    "UPDATE aircons ...",
                    params,
                    Exception('violates foreign key constraint "fk_aircons_store_id_stores"'),
                )
            raise AssertionError(f"unexpected sql: {sql}")

        repo = PostgresDeviceRepository(_FakeSessionFactory(behavior))
        with pytest.raises(IntegrityError):
            repo.update_aircon(store_id, aircon_id, {"name": "이름"})

    def test_where_clause_scopes_by_both_id_and_store_id(self):
        """codex High: id만으로 WHERE하면 서비스의 사전검증과 UPDATE 사이 TOCTOU 창에서
        다른 매장 소유 에어컨을 덮어쓸 수 있다 — WHERE에 store_id도 반드시 포함해야 한다."""
        store_id = uuid4()
        aircon_id = uuid4()
        now = datetime.now(timezone.utc)
        row = {
            "id": aircon_id,
            "store_id": store_id,
            "name": "이름",
            "brand": "WINIA",
            "protocol": "TCL112AC",
            "model": None,
            "rated_kw": Decimal("2.5"),
            "install_location": None,
            "status": "ACTIVE",
            "created_at": now,
            "updated_at": now,
        }
        engine = _CapturingSessionFactory(row=row)
        repo = PostgresDeviceRepository(engine)

        repo.update_aircon(store_id, aircon_id, {"name": "이름"})

        sql, params = engine.executed[0]
        assert "aircons.id" in sql and "aircons.store_id" in sql
        assert store_id in params.values()


def _client_with(store_id, aircon):
    repo = FakeDeviceRepository()
    store_repo = FakeStoreRepository()
    store_repo.stores.add(store_id)
    repo.aircons[aircon.id] = aircon
    usecase = UpdateAirconUsecase(AirconService(repo, repo, store_repo))
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api_v1_router)
    app.dependency_overrides[get_update_aircon_usecase] = lambda: usecase
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id="member-1",
        email="admin@example.com",
        is_platform_admin=True,
    )
    return TestClient(app), repo


def _make_aircon(store_id):
    now = datetime.now(timezone.utc)
    return Aircon(
        id=uuid4(),
        store_id=store_id,
        name="홀",
        brand="WINIA",
        protocol="TCL112AC",
        rated_kw=Decimal("2.5"),
        model="AP-2024",
        install_location="홀 남측",
        status="ACTIVE",
        created_at=now,
        updated_at=now,
    )


class TestUpdateAirconRouter:
    def test_partial_update_success(self):
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        client, repo = _client_with(store_id, aircon)
        res = client.patch(f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}", json={"name": "홀 A"})
        assert res.status_code == 200
        assert res.json()["data"]["name"] == "홀 A"
        assert repo.aircons[aircon.id].brand == "WINIA"  # 보존

    def test_clear_model_null(self):
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        client, repo = _client_with(store_id, aircon)
        res = client.patch(f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}", json={"model": None})
        assert res.status_code == 200
        assert res.json()["data"]["model"] is None

    def test_empty_patch_422(self):
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        client, _ = _client_with(store_id, aircon)
        res = client.patch(f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}", json={})
        assert res.status_code == 422

    def test_name_null_422(self):
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        client, _ = _client_with(store_id, aircon)
        res = client.patch(f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}", json={"name": None})
        assert res.status_code == 422

    def test_cross_tenant_404(self):
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        client, _ = _client_with(store_id, aircon)
        other = uuid4()
        res = client.patch(f"/api/v1/dashboard/stores/{other}/aircons/{aircon.id}", json={"name": "탈취"})
        assert res.status_code == 404

    def test_unknown_field_422(self):
        """codex Medium: extra=forbid — 스키마에 없는 필드(예: rated_kw)가 섞이면 422."""
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        client, _ = _client_with(store_id, aircon)
        res = client.patch(
            f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}",
            json={"name": "A", "rated_kw": 9},
        )
        assert res.status_code == 422


# --- 응답 계약 (codex P2: 도메인 모델 직노출 대신 응답 DTO 경유) ---

# fixture(docs 캡처 aircon-create.json)로 고정된 에어컨 mutation 응답 계약.
AIRCON_CONTRACT_FIELDS = {
    "id",
    "store_id",
    "name",
    "brand",
    "protocol",
    "model",
    "rated_kw",
    "install_location",
    "status",
    "created_at",
    "updated_at",
}


class _AirconWithInternal(Aircon):
    """도메인 모델에 내부 필드가 추가된 미래 상황 시뮬레이션."""

    internal_note: str = "ops-only"


class _StubUpdateUsecase:
    def __init__(self, aircon):
        self._aircon = aircon

    def execute(self, store_id, aircon_id, fields):
        return self._aircon


class _StubCreateUsecase:
    def __init__(self, aircon):
        self._aircon = aircon

    def execute(
        self,
        store_id,
        name,
        brand,
        protocol,
        rated_kw,
        model=None,
        install_location=None,
    ):
        return self._aircon


def _client_with_stub(aircon):
    from app.common.dependencies import get_create_aircon_usecase

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api_v1_router)
    app.dependency_overrides[get_update_aircon_usecase] = lambda: _StubUpdateUsecase(aircon)
    app.dependency_overrides[get_create_aircon_usecase] = lambda: _StubCreateUsecase(aircon)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardSession(
        member_id="member-1",
        email="admin@example.com",
        is_platform_admin=True,
    )
    return TestClient(app)


class TestAirconResponseContract:
    def test_update_response_has_exactly_contract_fields(self):
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        client, _ = _client_with(store_id, aircon)
        res = client.patch(f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}", json={"name": "홀 A"})
        assert res.status_code == 200
        assert set(res.json()["data"].keys()) == AIRCON_CONTRACT_FIELDS

    def test_update_new_domain_field_does_not_leak(self):
        """도메인 Aircon에 필드가 추가돼도 응답 DTO가 API 유출을 차단해야 한다."""
        store_id = uuid4()
        aircon = _AirconWithInternal(**_make_aircon(store_id).model_dump())
        client = _client_with_stub(aircon)
        res = client.patch(f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}", json={"name": "홀 A"})
        assert res.status_code == 200
        assert "internal_note" not in res.json()["data"]

    def test_create_new_domain_field_does_not_leak(self):
        store_id = uuid4()
        aircon = _AirconWithInternal(**_make_aircon(store_id).model_dump())
        client = _client_with_stub(aircon)
        res = client.post(
            f"/api/v1/dashboard/stores/{store_id}/aircons",
            json={"name": "홀", "brand": "WINIA", "protocol": "TCL112AC", "rated_kw": 2.5},
        )
        assert res.status_code == 200
        assert "internal_note" not in res.json()["data"]
        assert set(res.json()["data"].keys()) == AIRCON_CONTRACT_FIELDS
