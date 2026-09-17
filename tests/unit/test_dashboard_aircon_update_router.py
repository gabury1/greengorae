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
from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.application.device import UpdateAirconUsecase
from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.services.device.aircon_service import AirconService
from app.core.ports.external.dashboard_auth import DashboardSession
from app.core.ports.repositories.store_scope import ANY_STORE
from tests.conftest import FakeDeviceRepository, FakeStoreQueries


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


class _FakeResult:
    def __init__(self, row=None):
        self.row = row

    def mappings(self):
        return self

    def first(self):
        return self.row

    def one_or_none(self):
        """단건 슬롯(`find`)이 쓰는 관용구.

        이 double 은 행을 한 개(또는 None)만 들 수 있어 `.first()` 와 결과가 같다.
        진짜 `.one_or_none()` 은 2행 이상이면 `MultipleResultsFound` 를 던지는데,
        그 성질을 재는 것은 여기가 아니라 실 DB 통합 테스트의 몫이다 —
        여기서 흉내 내면 double 이 DB 를 재현하는 척하게 된다.
        """
        return self.row


class _SequencedSession:
    """실행된 (sql, params)를 기록하고 **호출 순서대로** 지정된 결과를 돌려주는 세션.

    U 는 한 트랜잭션에서 두 문장을 발행한다(락 SELECT → 통짜 UPDATE). 매 execute 마다
    같은 row 를 돌려주는 double 을 쓰면 락 SELECT 에도 최종 행을 답해서, 잘못 구현해도
    초록으로 통과한다 — 그래서 순서 있는 double 이어야 한다.

    `results` 원소가 예외면 그 문장에서 그 예외를 던진다.
    """

    def __init__(self, factory: "_SequencedSessionFactory"):
        self.factory = factory

    def execute(self, statement, params=None):
        sql = " ".join(str(statement).split())
        if params is None:
            # Core 표현식은 값을 statement에 바인딩한다 — 별도 params dict 대신
            # 컴파일된 파라미터에서 꺼낸다.
            try:
                params = dict(statement.compile().params)
            except Exception:
                params = {}
        index = len(self.factory.executed)
        self.factory.executed.append((sql, params))
        if index >= len(self.factory.results):
            raise AssertionError(f"예상보다 많은 문장이 실행됐다: {sql}")
        result = self.factory.results[index]
        if isinstance(result, Exception):
            raise result
        return _FakeResult(row=result)

    def commit(self):
        return None

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _SequencedSessionFactory:
    def __init__(self, *results):
        self.results = list(results)
        self.executed: list[tuple[str, dict]] = []

    def __call__(self):
        return _SequencedSession(self)


def _row(aircon_id, store_id, **overrides):
    now = datetime.now(timezone.utc)
    row = {
        "id": aircon_id,
        "store_id": store_id,
        # 미배정 — 이 슬롯은 존을 안 바꾸고 읽은 값을 그대로 되쓴다.
        "zone_id": None,
        "name": "홀",
        "brand": "WINIA",
        "protocol": "TCL112AC",
        "model": None,
        "rated_kw": Decimal("2.5"),
        "install_location": "홀 안쪽",
        "status": "ACTIVE",
        "created_at": now,
        "updated_at": now,
    }
    row.update(overrides)
    return row


def _rename(name):
    return lambda aircon: aircon.change_profile(name=name, now=datetime.now(timezone.utc))


class TestPostgresUpdateAirconConflict:
    def test_duplicate_name_update_raises_409(self):
        store_id = uuid4()
        aircon_id = uuid4()
        # 1문장: 락 SELECT(성공) → 2문장: UPDATE 가 유니크 위반.
        factory = _SequencedSessionFactory(
            _row(aircon_id, store_id),
            _dup_name_error({"name": "중복이름"}),
        )
        repo = PostgresAirconRepository(factory)

        with pytest.raises(AppException) as exc:
            repo.update(store_id=store_id, aircon_id=aircon_id, mutate=_rename("중복이름"))
        assert exc.value.error_code == DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN
        # detail 은 엔티티가 실제로 갖게 된 이름을 싣는다.
        assert "중복이름" in exc.value.message


class TestPostgresUpdateAirconLocking:
    """U 의 계약 — 잠그는 SELECT 에 경계 술어가 함께 걸리고, 되쓰기는 통짜다."""

    def test_locks_target_row_with_both_predicates_before_updating(self):
        aircon_id = uuid4()
        store_id = uuid4()
        factory = _SequencedSessionFactory(
            _row(aircon_id, store_id),
            _row(aircon_id, store_id, name="새이름"),
        )
        repo = PostgresAirconRepository(factory)

        repo.update(store_id=store_id, aircon_id=aircon_id, mutate=_rename("새이름"))

        assert len(factory.executed) == 2
        lock_sql, lock_params = factory.executed[0]

        # 첫 문장이 곧 잠그는 SELECT 다 — 경계 술어(store_id)가 락 술어에 함께 걸린다.
        # 이것이 cross-tenant 404 를 원자적으로 보장하는 기전이다.
        assert lock_sql.startswith("SELECT")
        assert "FOR UPDATE" in lock_sql
        # SELECT 컬럼 목록에도 두 이름이 나오므로 WHERE 절만 본다 — 여기서 느슨하게
        # 재면 경계 술어를 빼먹어도 초록이 된다.
        lock_where = lock_sql.split(" WHERE ", 1)[1]
        assert "aircons.id" in lock_where
        assert "aircons.store_id" in lock_where
        assert aircon_id in lock_params.values()
        assert store_id in lock_params.values()

    def test_update_is_whole_row_not_dynamic_set(self):
        """통짜 UPDATE — 화이트리스트 기반 부분 SET 이 사라졌다.

        전에는 `brand=:brand not in sql` 이 계약이었다(안 보낸 컬럼은 SET 에서 빠진다).
        지금은 정반대다: 락 SELECT 로 복원한 값을 전 컬럼 되쓰는 것이 "미제공 필드 보존"
        의 기전이다. 엔티티에 없는 컬럼이 하나라도 있으면 그 컬럼이 조용히 지워진다.
        """
        aircon_id = uuid4()
        store_id = uuid4()
        factory = _SequencedSessionFactory(
            _row(aircon_id, store_id, brand="WINIA", install_location="홀 안쪽"),
            _row(aircon_id, store_id, name="새이름", brand="WINIA", install_location="홀 안쪽"),
        )
        repo = PostgresAirconRepository(factory)

        result = repo.update(store_id=store_id, aircon_id=aircon_id, mutate=_rename("새이름"))

        update_sql, update_params = factory.executed[1]
        assert "UPDATE aircons SET" in update_sql
        for column in (
            "zone_id",
            "name",
            "brand",
            "protocol",
            "rated_kw",
            "model",
            "install_location",
            "status",
            "created_at",
            "updated_at",
        ):
            assert f"{column}=:{column}" in update_sql, f"{column} 이 SET 에 없다"
        assert "RETURNING" in update_sql
        # WHERE 는 갱신에도 그대로 걸린다.
        update_where = update_sql.split(" WHERE ", 1)[1]
        assert "aircons.id" in update_where and "aircons.store_id" in update_where

        # 미제공 필드는 락 SELECT 로 복원한 값이 그대로 되쓰인다.
        assert update_params["brand"] == "WINIA"
        assert update_params["install_location"] == "홀 안쪽"
        assert update_params["name"] == "새이름"

        # RETURNING row → 엔티티 재구성
        assert isinstance(result, Aircon)
        assert result.name == "새이름"
        assert result.brand == "WINIA"

    def test_no_locked_row_raises_404_not_500(self):
        """대상이 없거나 타 매장 것이면 **잠그는 SELECT** 가 0행 → 즉시 404.

        전에는 UPDATE 의 RETURNING 이 비는 것으로 판정했다(사전조회와 쓰기 사이의
        TOCTOU 창). 지금은 판정이 락 술어로 올라가 그 창 자체가 없다.
        """
        store_id = uuid4()
        aircon_id = uuid4()
        factory = _SequencedSessionFactory(None)
        repo = PostgresAirconRepository(factory)

        with pytest.raises(AppException) as exc:
            repo.update(store_id=store_id, aircon_id=aircon_id, mutate=_rename("이름"))
        assert exc.value.error_code == DeviceErrorCode.AIRCON_NOT_FOUND
        # UPDATE 는 발행되지 않는다 — 락 SELECT 하나로 끝난다.
        assert len(factory.executed) == 1

    def test_mutate_exception_prevents_the_update_statement(self):
        """콜백이 거부하면 UPDATE 문이 아예 발행되지 않는다(write_tx 가 커밋 없이 끝난다)."""
        store_id = uuid4()
        aircon_id = uuid4()
        factory = _SequencedSessionFactory(_row(aircon_id, store_id))
        repo = PostgresAirconRepository(factory)

        def _too_long(aircon):
            aircon.change_profile(name="가" * 101, now=datetime.now(timezone.utc))

        with pytest.raises(AppException) as exc:
            repo.update(store_id=store_id, aircon_id=aircon_id, mutate=_too_long)
        assert exc.value.error_code == DeviceErrorCode.AIRCON_PROFILE_FIELD_TOO_LONG
        assert len(factory.executed) == 1

    def test_unrelated_integrity_error_is_reraised_not_409(self):
        """FK 등 다른 제약 위반은 AppException으로 변환하지 않고 그대로 전파한다."""
        store_id = uuid4()
        aircon_id = uuid4()
        factory = _SequencedSessionFactory(
            _row(aircon_id, store_id),
            IntegrityError(
                "UPDATE aircons ...",
                {},
                Exception('violates foreign key constraint "fk_aircons_store_id_stores"'),
            ),
        )
        repo = PostgresAirconRepository(factory)

        with pytest.raises(IntegrityError):
            repo.update(store_id=store_id, aircon_id=aircon_id, mutate=_rename("이름"))


class TestPostgresFindAircon:
    """R 슬롯 두 arm — 경계 있는 조회와 `ANY_STORE` 전역 조회."""

    def test_store_scoped_find_carries_the_boundary_predicate(self):
        aircon_id = uuid4()
        store_id = uuid4()
        factory = _SequencedSessionFactory(_row(aircon_id, store_id))
        repo = PostgresAirconRepository(factory)

        repo.find(store_id=store_id, aircon_id=aircon_id)

        sql, params = factory.executed[0]
        # SELECT 컬럼 목록에도 store_id 가 나오므로 WHERE 절만 본다.
        where = sql.split(" WHERE ", 1)[1]
        assert "aircons.id" in where
        assert "aircons.store_id" in where
        assert store_id in params.values()
        # 읽기라 잠그지 않는다.
        assert "FOR UPDATE" not in sql

    def test_any_store_find_drops_the_boundary_predicate(self):
        aircon_id = uuid4()
        factory = _SequencedSessionFactory(_row(aircon_id, uuid4()))
        repo = PostgresAirconRepository(factory)

        repo.find(store_id=ANY_STORE, aircon_id=aircon_id)

        sql, _ = factory.executed[0]
        where = sql.split(" WHERE ", 1)[1]
        assert "aircons.id" in where
        assert "aircons.store_id" not in where


def _client_with(store_id, aircon):
    repo = FakeDeviceRepository()
    store_repo = FakeStoreQueries()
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

    def test_unchanged_name_is_200_not_4xx(self):
        """무변경 PATCH 는 200 이다(은수 결정, 2026-07-31).

        이 레포의 정본 PATCH 예제(wire 스냅샷 `dashboard_update_aircon`)가 무변경
        rename 이다. 전에는 저장소의 "빈 SET → 현재 상태 200" 분기가 이걸 떠받쳤고,
        엔티티는 `AIRCON_PROFILE_NOT_CHANGED` 로 거부했다(호출부 0이라 안 터졌다).
        U 밑에서는 엔티티가 실제로 불리므로, 걷지 않으면 오늘 200 이 400 이 된다.
        """
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        client, repo = _client_with(store_id, aircon)
        before = repo.aircons[aircon.id].updated_at

        res = client.patch(
            f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}",
            json={"name": aircon.name},
        )

        assert res.status_code == 200
        assert res.json()["data"]["name"] == aircon.name
        # 전이가 아니므로 수정 시각도 안 움직인다.
        assert repo.aircons[aircon.id].updated_at == before

    def test_clearing_an_already_empty_model_is_200(self):
        """`{"model": null}` 인데 이미 null — 오늘 200 이다(SET 이 비지 않아 UPDATE 가 돈다)."""
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        aircon.model = None
        client, repo = _client_with(store_id, aircon)
        before = repo.aircons[aircon.id].updated_at

        res = client.patch(
            f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}",
            json={"model": None},
        )

        assert res.status_code == 200
        assert res.json()["data"]["model"] is None
        assert repo.aircons[aircon.id].updated_at == before

    def test_same_install_location_is_200(self):
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        client, repo = _client_with(store_id, aircon)
        before = repo.aircons[aircon.id].updated_at

        res = client.patch(
            f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}",
            json={"install_location": aircon.install_location},
        )

        assert res.status_code == 200
        assert repo.aircons[aircon.id].updated_at == before

    def test_partial_patch_with_one_unchanged_field_still_applies_the_other(self):
        """`{"name": 기존값, "model": "새값"}` — 설계문서가 F 로 못박은 바로 그 조합."""
        store_id = uuid4()
        aircon = _make_aircon(store_id)
        client, repo = _client_with(store_id, aircon)

        res = client.patch(
            f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}",
            json={"name": aircon.name, "model": "새모델"},
        )

        assert res.status_code == 200
        assert res.json()["data"]["model"] == "새모델"
        assert repo.aircons[aircon.id].name == aircon.name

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
    # NOTE **엔티티가 아니라 `AirconDetailResult` 를 돌려준다** — 실제 유즈케이스가 그렇다.
    # 대역이 엔티티를 그대로 주면 "유출을 무엇이 막나" 를 엉뚱한 자리에서 재게 된다
    # (2026-08-04 에 응답 DTO 를 걷고 Result 가 그 자리를 졌다).
    def __init__(self, aircon):
        self._aircon = aircon

    def execute(self, *, admin, store_id, aircon_id, **fields):
        return AirconDetailResult.of(self._aircon)


class _StubCreateUsecase:
    def __init__(self, aircon):
        self._aircon = aircon

    def execute(
        self,
        admin,  # 라우터가 세션을 첫 인자로 넘긴다 — 감사에 "누가" 를 남기기 위해서다
        store_id,
        name,
        brand,
        protocol,
        rated_kw,
        model=None,
        install_location=None,
    ):
        return AirconDetailResult.of(self._aircon)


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
        """도메인 Aircon에 필드가 추가돼도 `AirconDetailResult` 가 API 유출을 차단해야 한다."""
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
