# TG-197 에어컨 Update Endpoint + 대시보드 model/설치위치 필드 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 에어컨 필드(name/brand/model/install_location) 수정 endpoint를 BE에 신설하고, 대시보드 create/edit 양쪽에 model·설치위치 필드를 노출·활성화한다.

**Architecture:** BE는 헥사고날 — DTO → 라우터 → usecase → domain service → port → postgres adapter 전 계층에 update 경로를 추가한다. 핵심은 PATCH partial-update의 null 의미론: "제공된 필드 dict"(`model_dump(exclude_unset=True)`)를 라우터에서 뽑아 usecase/repo까지 그대로 흘려, omitted(안 건드림)와 explicit null(값 비우기)을 구분한다. 프론트는 타입·매퍼·클라이언트·라우트·모달을 확장한다.

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy Core(text SQL) / Pydantic v2 / pytest (BE), Next.js App Router / TypeScript / React (web-dashboard).

## Global Constraints

- BE는 CLAUDE.md 기능 사이클을 지킨다: 분석 → 엣지케이스+happy 테스트 작성 → RED 확인 → 최소 구현 → GREEN 확인. unrelated refactor 금지.
- 편집 가능 필드는 **name, brand, model, install_location 4개만**. protocol/rated_kw는 TG-197 스코프 밖 — 건드리지 않는다.
- `name`/`brand`는 explicit null 금지(422). `model`/`install_location`만 null 허용(값 비우기).
- 빈 PATCH(`{}` — 제공 필드 0개)는 거부(422).
- 이름 중복 변경은 `uq_aircons_store_id_name` IntegrityError를 409 `DASHBOARD_AIRCON_NAME_TAKEN`으로 변환한다(insert_aircon과 동일 미러링). raw 500 금지.
- 소유권 검증: update 전 `find_aircon(store_id, aircon_id)`로 매장 소속 확인, 없으면 `AIRCON_NOT_FOUND`(404).
- "가짜 성공" 금지: 프론트 저장 버튼은 실제 PATCH 성공 시에만 성공 토스트.

---

## File Structure

**BE (tempio-server, repo root `be/`):**
- `app/core/adapters/inbound/dto/dashboard_request.py` — `UpdateAirconRequest` DTO 추가
- `app/core/adapters/inbound/dto/dashboard_response.py` — `DashboardAirconResponse`에 `model` 필드 추가
- `app/core/ports/device_repository.py` — `update_aircon` 포트 시그니처 추가
- `app/core/adapters/outbound/postgres_device_repository.py` — `update_aircon` 구현
- `app/core/domain/services/aircon_service.py` — `update` 메서드 추가
- `app/core/application/dashboard/update_aircon_usecase.py` — **신규** `UpdateAirconUsecase`
- `app/core/application/dashboard/__init__.py` + `app/core/application/__init__.py` — export
- `app/common/container.py` — `update_aircon_usecase` dataclass 필드 + 생성
- `app/common/dependencies.py` — `get_update_aircon_usecase` provider
- `app/core/adapters/inbound/dashboard_router.py` — `PATCH /stores/{store_id}/aircons/{aircon_id}` + get_store_detail 매핑에 `model` 추가
- `tests/conftest.py` — `FakeDeviceRepository.update_aircon`
- `tests/test_aircon_service.py` — service 테스트 추가
- `tests/unit/test_dashboard_aircon_update_router.py` — **신규** 라우터 테스트

**Frontend (web-dashboard, repo root `web-dashboard/`):**
- `src/lib/types.ts` — `AirconListItem`에 `model`/`install_location`
- `src/lib/api/mappers.ts` — `BeAircon` 타입 + 매핑
- `src/lib/api/index.ts` — `updateAircon()` + `createAircon` input에 필드 추가
- `app/api/dashboard/stores/[storeId]/aircons/route.ts` — POST가 model/install_location forward
- `app/api/dashboard/stores/[storeId]/aircons/[airconId]/route.ts` — `PATCH` 핸들러 추가
- `src/components/device-manage-section.tsx` — create/edit 모달 필드 + `handleAirconEdit` 활성화

---

# Part A — Backend (tempio-server)

작업 디렉토리: `cd be`. 모든 `pytest`/`git` 명령은 `be/`에서 실행.

### Task 1: `UpdateAirconRequest` DTO + 검증

**Files:**
- Modify: `app/core/adapters/inbound/dto/dashboard_request.py` (뒤 `CreateAirconRequest` 아래에 추가, line ~33)
- Test: `tests/unit/test_dashboard_aircon_update_router.py` (신규, DTO 검증 부분)

**Interfaces:**
- Produces: `UpdateAirconRequest(BaseModel)` — fields `name: Optional[str]`, `brand: Optional[str]`, `model: Optional[str]`, `install_location: Optional[str]`, 전부 default 미지정(unset 구분용). `model_validator(mode="after")`가 (a) 제공 필드 0개 → ValueError, (b) `name`/`brand`가 제공됐으나 None → ValueError.

- [ ] **Step 1: 실패 테스트 작성**

`tests/unit/test_dashboard_aircon_update_router.py` 상단에 DTO 검증 테스트:

```python
import pytest
from pydantic import ValidationError

from app.core.adapters.inbound.dto.dashboard_request import UpdateAirconRequest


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
```

- [ ] **Step 2: RED 확인**

Run: `uv run pytest tests/unit/test_dashboard_aircon_update_router.py::TestUpdateAirconRequestValidation -v`
Expected: FAIL — `ImportError: cannot import name 'UpdateAirconRequest'`

- [ ] **Step 3: 구현**

`dashboard_request.py`의 `CreateAirconRequest` 정의 바로 아래에 추가 (파일 상단 pydantic import에 `model_validator`가 없으면 추가):

```python
class UpdateAirconRequest(BaseModel):
    # 4개 필드 모두 default=None + model_fields_set으로 omitted vs explicit-null을 구분한다.
    # (pydantic v2 표준: explicit None을 보내면 해당 키가 model_fields_set에 포함됨.)
    name: Optional[str] = None
    brand: Optional[str] = None
    model: Optional[str] = None
    install_location: Optional[str] = None

    @model_validator(mode="after")
    def _validate_partial(self) -> "UpdateAirconRequest":
        provided = self.model_fields_set
        if not provided:
            raise ValueError("수정할 필드가 최소 하나 있어야 합니다.")
        # name/brand는 값을 비울 수 없음 (null 금지). model/install_location만 clear 허용.
        for non_nullable in ("name", "brand"):
            if non_nullable in provided and getattr(self, non_nullable) is None:
                raise ValueError(f"{non_nullable}은(는) 비울 수 없습니다.")
        return self
```

- [ ] **Step 4: GREEN 확인**

Run: `uv run pytest tests/unit/test_dashboard_aircon_update_router.py::TestUpdateAirconRequestValidation -v`
Expected: PASS (5 passed)

- [ ] **Step 5: 커밋**

```bash
git add app/core/adapters/inbound/dto/dashboard_request.py tests/unit/test_dashboard_aircon_update_router.py
git commit -m "feat(tg-197): UpdateAirconRequest DTO with partial-update validation"
```

---

### Task 2: Port + Fake repo + `AirconService.update`

**Files:**
- Modify: `app/core/ports/device_repository.py:15` (insert_aircon 아래)
- Modify: `tests/conftest.py:148` (Fake insert_aircon 아래)
- Modify: `app/core/domain/services/aircon_service.py:26` (create 아래)
- Test: `tests/test_aircon_service.py` (새 클래스)

**Interfaces:**
- Produces: `DeviceRepository.update_aircon(self, aircon_id: UUID, fields: dict) -> Aircon` — `fields`는 name/brand/model/install_location 중 제공된 것만 담긴 dict(값에 None 포함 가능).
- Produces: `AirconService.update(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon` — 소유권 검증 후 repo 위임.
- Consumes: `find_aircon(store_id, aircon_id)` (기존).

- [ ] **Step 1: 실패 테스트 작성**

`tests/test_aircon_service.py` 하단에 추가 (`make_aircon` import는 파일 상단에 이미 있음):

```python
class TestAirconServiceUpdate:

    def test_update_name_only_preserves_rest(self, aircon_service, fake_repo):
        """name만 바꾸면 나머지 필드는 그대로 보존."""
        store_id = uuid4()
        fake_repo.stores.add(store_id)
        aircon = make_aircon(store_id, name="홀", brand="WINIA")
        aircon.model = "AP-2024"
        aircon.install_location = "홀 남측"
        fake_repo.aircons[aircon.id] = aircon

        result = aircon_service.update(store_id, aircon.id, {"name": "홀 A"})

        assert result.name == "홀 A"
        assert result.brand == "WINIA"
        assert result.model == "AP-2024"
        assert result.install_location == "홀 남측"

    def test_update_clear_model_and_location(self, aircon_service, fake_repo):
        """explicit None으로 model/install_location을 비울 수 있다."""
        store_id = uuid4()
        fake_repo.stores.add(store_id)
        aircon = make_aircon(store_id)
        aircon.model = "AP-2024"
        aircon.install_location = "홀 남측"
        fake_repo.aircons[aircon.id] = aircon

        result = aircon_service.update(store_id, aircon.id, {"model": None, "install_location": None})

        assert result.model is None
        assert result.install_location is None

    def test_update_cross_tenant_not_found(self, aircon_service, fake_repo):
        """다른 store_id로 수정 시 AIRCON_NOT_FOUND."""
        owner = uuid4()
        other = uuid4()
        fake_repo.stores.add(owner)
        fake_repo.stores.add(other)
        aircon = make_aircon(owner)
        fake_repo.aircons[aircon.id] = aircon

        with pytest.raises(AppException) as exc_info:
            aircon_service.update(other, aircon.id, {"name": "탈취"})
        assert exc_info.value.error_code == DashboardErrorCode.AIRCON_NOT_FOUND
```

- [ ] **Step 2: RED 확인**

Run: `uv run pytest tests/test_aircon_service.py::TestAirconServiceUpdate -v`
Expected: FAIL — `AttributeError: 'AirconService' object has no attribute 'update'` (또는 Fake repo에 update_aircon 없음)

- [ ] **Step 3: 구현 (3파일)**

`device_repository.py` — insert_aircon 시그니처 아래에 추가:

```python
    def update_aircon(self, aircon_id: UUID, fields: dict) -> Aircon: ...
```

`aircon_service.py` — `create` 메서드 아래에 추가:

```python
    def update(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        if self.repo.find_aircon(store_id, aircon_id) is None:
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        return self.repo.update_aircon(aircon_id, fields)
```

`tests/conftest.py` — `FakeDeviceRepository.delete_aircon` 위/아래에 추가:

```python
    def update_aircon(self, aircon_id: UUID, fields: dict) -> Aircon:
        aircon = self.aircons[aircon_id]
        data = aircon.model_dump()
        for key in ("name", "brand", "model", "install_location"):
            if key in fields:
                data[key] = fields[key]
        data["updated_at"] = datetime.now(timezone.utc)
        updated = Aircon(**data)
        self.aircons[aircon_id] = updated
        return updated
```

- [ ] **Step 4: GREEN 확인**

Run: `uv run pytest tests/test_aircon_service.py -v`
Expected: PASS (기존 create/delete/get_detail 테스트 + 새 update 3건)

- [ ] **Step 5: 커밋**

```bash
git add app/core/ports/device_repository.py app/core/domain/services/aircon_service.py tests/conftest.py tests/test_aircon_service.py
git commit -m "feat(tg-197): AirconService.update + update_aircon port + fake repo"
```

---

### Task 3: `UpdateAirconUsecase` + exports + 배선

**Files:**
- Create: `app/core/application/dashboard/update_aircon_usecase.py`
- Modify: `app/core/application/dashboard/__init__.py` (import + `__all__`)
- Modify: `app/core/application/__init__.py` (import + `__all__`)
- Modify: `app/common/container.py:129` (dataclass 필드) 및 `:301` (생성)
- Modify: `app/common/dependencies.py:218` (provider)

**Interfaces:**
- Produces: `UpdateAirconUsecase(aircon_service).execute(store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon`
- Produces: `get_update_aircon_usecase(request) -> UpdateAirconUsecase`; `AppContainer.update_aircon_usecase`

- [ ] **Step 1: usecase 파일 생성**

`app/core/application/dashboard/update_aircon_usecase.py`:

```python
from uuid import UUID
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.device import Aircon

class UpdateAirconUsecase:
    """에어컨 필드 수정 유즈케이스.

    실행 흐름:
        1. 매장 소속 검증 (AirconService.update 내부의 find_aircon)
        2. 제공된 필드만 부분 수정 후 반환
    """

    def __init__(self, aircon_service: AirconService):
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        return self._aircon_service.update(store_id, aircon_id, fields)
```

- [ ] **Step 2: export 추가**

`app/core/application/dashboard/__init__.py`: `CreateAirconUsecase` import 줄 아래에
`from app.core.application.dashboard.update_aircon_usecase import UpdateAirconUsecase` 추가하고, `__all__`에 `"UpdateAirconUsecase",` 추가.

`app/core/application/__init__.py`: 동일하게 dashboard import 블록에 `UpdateAirconUsecase` 추가, `__all__`에 `"UpdateAirconUsecase",` 추가.

- [ ] **Step 3: container 배선**

`app/common/container.py`:
- import 블록(line ~23, `CreateAirconUsecase` 근처)에 `UpdateAirconUsecase,` 추가.
- dataclass 필드(line ~125, `create_aircon_usecase: CreateAirconUsecase` 아래)에 추가:
  ```python
  update_aircon_usecase: UpdateAirconUsecase
  ```
- 생성부(line ~297, `create_aircon_usecase=CreateAirconUsecase(aircon_service),` 아래)에 추가:
  ```python
  update_aircon_usecase=UpdateAirconUsecase(aircon_service),
  ```

- [ ] **Step 4: dependency provider**

`app/common/dependencies.py`:
- import 블록(line ~15)에 `UpdateAirconUsecase,` 추가.
- `get_create_aircon_usecase` 아래(line ~220)에 추가:
  ```python
  def get_update_aircon_usecase(request: Request) -> UpdateAirconUsecase:
      return get_container(request).update_aircon_usecase
  ```

- [ ] **Step 5: import/조립 검증**

Run: `uv run python -c "from app.common.container import build_app_container; from app.common.config import Settings; build_app_container(Settings())"`
Expected: 예외 없이 종료 (DI 그래프 조립 성공). DB 연결 에러가 나면 조립 자체는 통과한 것 — import/dataclass 필드 누락이 아니면 OK. 애매하면 `uv run python -c "import app.common.container, app.common.dependencies, app.core.application"`로 import만 검증.

- [ ] **Step 6: 커밋**

```bash
git add app/core/application app/common/container.py app/common/dependencies.py
git commit -m "feat(tg-197): UpdateAirconUsecase + DI wiring"
```

---

### Task 4: Postgres `update_aircon` 구현 (dynamic UPDATE + 409)

**Files:**
- Modify: `app/core/adapters/outbound/postgres_device_repository.py:207` (insert_aircon `return self._aircon(row)` 아래)
- Test: `tests/unit/test_dashboard_aircon_update_router.py` (repo conflict 변환 테스트)

**Interfaces:**
- Consumes: `IntegrityError`(이미 import됨), `DashboardErrorCode.DASHBOARD_AIRCON_NAME_TAKEN`(이미 사용중).
- Produces: `update_aircon(aircon_id, fields)` — allowlist 컬럼만 SET, `updated_at=now()`, `RETURNING *` → `Aircon`.

- [ ] **Step 1: 실패 테스트 작성**

`tests/unit/test_dashboard_aircon_update_router.py`에 클래스 추가. 기존 `test_dashboard_aircon_name_conflict.py`의 Fake 커넥션 패턴을 재사용해 UPDATE에서 IntegrityError를 던진다:

```python
from typing import Any
from uuid import uuid4
from sqlalchemy.exc import IntegrityError
from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.postgres_device_repository import PostgresDeviceRepository


def _dup_name_error(params) -> IntegrityError:
    return IntegrityError(
        "UPDATE aircons ...",
        params,
        Exception('duplicate key value violates unique constraint "uq_aircons_store_id_name"'),
    )


class _FakeConn:
    def __init__(self, behavior):
        self.behavior = behavior
    def execute(self, statement, params=None):
        return self.behavior(str(statement).lower(), params or {})
    def __enter__(self): return self
    def __exit__(self, *a): return False


class _FakeEngine:
    def __init__(self, behavior): self.behavior = behavior
    def begin(self): return _FakeConn(self.behavior)
    def connect(self): return _FakeConn(self.behavior)


class TestPostgresUpdateAirconConflict:
    def test_duplicate_name_update_raises_409(self):
        aircon_id = uuid4()
        def behavior(sql, params):
            if "update aircons" in sql:
                raise _dup_name_error(params)
            raise AssertionError(f"unexpected sql: {sql}")
        repo = PostgresDeviceRepository(_FakeEngine(behavior))
        with pytest.raises(AppException) as exc:
            repo.update_aircon(aircon_id, {"name": "중복이름"})
        assert exc.value.error_code == DashboardErrorCode.DASHBOARD_AIRCON_NAME_TAKEN
```

> 참고: `PostgresDeviceRepository` 생성자 시그니처(`engine` 주입 여부)를 `test_dashboard_aircon_name_conflict.py`에서 확인하고 그 방식과 정확히 맞춘다.

- [ ] **Step 2: RED 확인**

Run: `uv run pytest tests/unit/test_dashboard_aircon_update_router.py::TestPostgresUpdateAirconConflict -v`
Expected: FAIL — `AttributeError: ... has no attribute 'update_aircon'`

- [ ] **Step 3: 구현**

`postgres_device_repository.py`의 insert_aircon 아래에 추가:

```python
    def update_aircon(self, aircon_id: UUID, fields: dict) -> Aircon:
        # allowlist된 컬럼만 SET에 넣는다 (SQL injection / 미허용 필드 차단).
        allowed = ("name", "brand", "model", "install_location")
        set_cols = [col for col in allowed if col in fields]
        if not set_cols:
            # DTO/service에서 이미 막지만 방어적으로 현재 상태를 반환.
            existing = self.find_aircon_by_id(aircon_id)
            if existing is None:
                raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
            return existing
        set_clause = ", ".join(f"{col} = :{col}" for col in set_cols) + ", updated_at = now()"
        params = {"id": str(aircon_id), **{col: fields[col] for col in set_cols}}
        try:
            with self.engine.begin() as conn:
                row = conn.execute(
                    text(f"UPDATE aircons SET {set_clause} WHERE id = :id RETURNING *"),
                    params,
                ).mappings().first()
        except IntegrityError as exc:
            if "uq_aircons_store_id_name" in str(exc.orig):
                raise AppException(
                    DashboardErrorCode.DASHBOARD_AIRCON_NAME_TAKEN,
                    detail=f"이미 매장에서 사용 중인 에어컨 이름입니다: {fields.get('name')}",
                ) from exc
            raise
        return self._aircon(row)
```

`AppException`/`DashboardErrorCode`가 이 파일에 이미 import돼 있는지 확인(insert_aircon이 쓰므로 있음).

- [ ] **Step 4: GREEN 확인**

Run: `uv run pytest tests/unit/test_dashboard_aircon_update_router.py::TestPostgresUpdateAirconConflict -v`
Expected: PASS

- [ ] **Step 5: 커밋**

```bash
git add app/core/adapters/outbound/postgres_device_repository.py tests/unit/test_dashboard_aircon_update_router.py
git commit -m "feat(tg-197): postgres update_aircon dynamic UPDATE + name-conflict 409"
```

---

### Task 5: 라우터 PATCH endpoint + 응답에 `model` 추가

**Files:**
- Modify: `app/core/adapters/inbound/dashboard_router.py` — import(`UpdateAirconRequest`, `UpdateAirconUsecase`, `get_update_aircon_usecase`), delete_aircon endpoint(line ~399) 아래에 PATCH 추가, get_store_detail의 `DashboardAirconResponse(...)` 매핑(line ~193)에 `model=aircon.model` 추가.
- Modify: `app/core/adapters/inbound/dto/dashboard_response.py:55` — `DashboardAirconResponse`에 `model: Optional[str] = None` 추가.
- Test: `tests/unit/test_dashboard_aircon_update_router.py` (라우터 레벨)

**Interfaces:**
- Consumes: `UpdateAirconRequest`(Task 1), `get_update_aircon_usecase`(Task 3).
- Produces: `PATCH /stores/{store_id}/aircons/{aircon_id}` → `success(updated_aircon)`.

- [ ] **Step 1: 실패 테스트 작성**

`test_dashboard_aircon_name_conflict.py`의 TestClient 조립 패턴(FastAPI app + `register_error_handlers` + `api_v1_router` + `dependency_overrides`로 `get_update_aircon_usecase`와 `get_dashboard_admin_session` 오버라이드)을 그대로 참고. `get_update_aircon_usecase`는 `UpdateAirconUsecase(AirconService(FakeDeviceRepository()))`로 오버라이드한다.

```python
from datetime import datetime, timezone
from decimal import Decimal
from fastapi import FastAPI
from fastapi.testclient import TestClient
from app.common.dependencies import get_update_aircon_usecase, get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.dashboard import UpdateAirconUsecase
from app.core.domain.services.aircon_service import AirconService
from app.core.domain.models.device import Aircon
from app.core.ports.dashboard_auth import DashboardAdminSession
from tests.conftest import FakeDeviceRepository  # export되어 있지 않으면 conftest에서 import 경로 확인


def _client_with(store_id, aircon):
    repo = FakeDeviceRepository()
    repo.stores.add(store_id)
    repo.aircons[aircon.id] = aircon
    usecase = UpdateAirconUsecase(AirconService(repo))
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api_v1_router)
    app.dependency_overrides[get_update_aircon_usecase] = lambda: usecase
    app.dependency_overrides[get_dashboard_admin_session] = lambda: DashboardAdminSession(member_id=uuid4())
    return TestClient(app), repo


def _make_aircon(store_id):
    now = datetime.now(timezone.utc)
    return Aircon(id=uuid4(), store_id=store_id, name="홀", brand="WINIA", protocol="TCL112AC",
                  rated_kw=Decimal("2.5"), model="AP-2024", install_location="홀 남측",
                  status="ACTIVE", created_at=now, updated_at=now)


class TestUpdateAirconRouter:
    def test_partial_update_success(self):
        store_id = uuid4(); aircon = _make_aircon(store_id)
        client, repo = _client_with(store_id, aircon)
        res = client.patch(f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}", json={"name": "홀 A"})
        assert res.status_code == 200
        assert res.json()["data"]["name"] == "홀 A"
        assert repo.aircons[aircon.id].brand == "WINIA"  # 보존

    def test_clear_model_null(self):
        store_id = uuid4(); aircon = _make_aircon(store_id)
        client, repo = _client_with(store_id, aircon)
        res = client.patch(f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}", json={"model": None})
        assert res.status_code == 200
        assert res.json()["data"]["model"] is None

    def test_empty_patch_422(self):
        store_id = uuid4(); aircon = _make_aircon(store_id)
        client, _ = _client_with(store_id, aircon)
        res = client.patch(f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}", json={})
        assert res.status_code == 422

    def test_name_null_422(self):
        store_id = uuid4(); aircon = _make_aircon(store_id)
        client, _ = _client_with(store_id, aircon)
        res = client.patch(f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon.id}", json={"name": None})
        assert res.status_code == 422

    def test_cross_tenant_404(self):
        store_id = uuid4(); aircon = _make_aircon(store_id)
        client, _ = _client_with(store_id, aircon)
        other = uuid4()
        res = client.patch(f"/api/v1/dashboard/stores/{other}/aircons/{aircon.id}", json={"name": "탈취"})
        assert res.status_code == 404
```

> URL prefix(`/api/v1/dashboard/...`)와 `DashboardAdminSession` 생성 시그니처는 `test_dashboard_aircon_name_conflict.py`에서 실제 값을 복사해 맞춘다. `FakeDeviceRepository`가 `tests.conftest`에서 import 가능한지 확인(불가하면 conftest의 fixture 재사용).

- [ ] **Step 2: RED 확인**

Run: `uv run pytest tests/unit/test_dashboard_aircon_update_router.py::TestUpdateAirconRouter -v`
Expected: FAIL — 404 (라우트 없음) 또는 import 에러

- [ ] **Step 3: 구현**

`dashboard_response.py` — `DashboardAirconResponse`에 필드 추가:

```python
class DashboardAirconResponse(BaseModel):
    id: str
    name: str
    brand: str
    protocol: str
    status: str
    model: Optional[str] = None
    install_location: Optional[str] = None
```

`dashboard_router.py`:
- import에 `UpdateAirconRequest`(dto request), `UpdateAirconUsecase`, `get_update_aircon_usecase` 추가.
- get_store_detail의 `DashboardAirconResponse(...)` 생성(line ~193)에 `model=aircon.model,` 추가.
- `delete_aircon` endpoint 아래(line ~399, `# --- 노드 페어링 ---` 위)에 추가:

```python
@dashboard_router.patch("/stores/{store_id}/aircons/{aircon_id}")
def update_aircon(
    store_id: UUID,
    aircon_id: UUID,
    req: UpdateAirconRequest,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: UpdateAirconUsecase = Depends(get_update_aircon_usecase),
):
    fields = req.model_dump(exclude_unset=True)
    result = usecase.execute(store_id, aircon_id, fields)
    return success(result)
```

- [ ] **Step 4: GREEN 확인**

Run: `uv run pytest tests/unit/test_dashboard_aircon_update_router.py -v`
Expected: PASS (DTO + repo conflict + router 전체)

- [ ] **Step 5: BE 전체 회귀**

Run: `uv run pytest -q`
Expected: 전부 PASS. 실패/warning 있으면 원인 보고.

- [ ] **Step 6: 커밋**

```bash
git add app/core/adapters/inbound/dashboard_router.py app/core/adapters/inbound/dto/dashboard_response.py tests/unit/test_dashboard_aircon_update_router.py
git commit -m "feat(tg-197): PATCH aircon update endpoint + model in response"
```

**[게이트 A — BE 사용자 검사]** 여기서 멈추고 사용자에게 BE 완료를 알린다. 원하면 `/codex challenge`(consult 세션 `019f3708-cb81-7c00-8fe3-aa36145f43a6` 이어쓰기)로 적대 검증 후 프론트로 진행.

---

# Part B — Frontend (web-dashboard)

작업 디렉토리: `cd web-dashboard`. BE PATCH가 배포/기동된 뒤 실동작 검증.

### Task 6: 타입 + 매퍼에 model/install_location 추가

**Files:**
- Modify: `src/lib/types.ts:155` (`AirconListItem`)
- Modify: `src/lib/api/mappers.ts` (`BeAircon` aircon 타입 ~line 92, 매핑 ~line 294)

**Interfaces:**
- Produces: `AirconListItem`에 `model: string | null`, `install_location: string | null`.

- [ ] **Step 1: 타입 확장**

`src/lib/types.ts`의 `AirconListItem`에 필드 추가:

```typescript
export type AirconListItem = {
  id: string;
  label: string;
  brand: string;
  model: string | null;
  install_location: string | null;
  store_id: string | null;
  store_name: string | null;
  hub_id: string | null;
  hub_label: string | null;
  nodes: AirconNodeSlot[];
  status: DeviceStatus;
};
```

- [ ] **Step 2: 매퍼 확장**

`src/lib/api/mappers.ts`:
- `BeAircon`(또는 `BeAirconWithNodes["aircon"]`) 타입에 `model?: string | null;`, `install_location?: string | null;` 추가.
- aircon → `AirconListItem` 매핑부(line ~294)에 추가:
  ```typescript
      model: item.aircon.model ?? null,
      install_location: item.aircon.install_location ?? null,
  ```

- [ ] **Step 3: 타입체크**

Run: `npm run typecheck` (없으면 `npx tsc --noEmit`)
Expected: 통과. `AirconListItem` 새 필드 미충족 에러가 나면 해당 소비처 수정.

- [ ] **Step 4: 커밋**

```bash
git add src/lib/types.ts src/lib/api/mappers.ts
git commit -m "feat(tg-197): surface aircon model/install_location in types + mapper"
```

---

### Task 7: 클라이언트 `updateAircon` + PATCH 라우트 + create forward 수정

**Files:**
- Modify: `src/lib/api/index.ts:228` (`createAircon` input 확장), 아래에 `updateAircon` 추가
- Modify: `app/api/dashboard/stores/[storeId]/aircons/route.ts` (POST가 model/install_location forward)
- Modify: `app/api/dashboard/stores/[storeId]/aircons/[airconId]/route.ts` (PATCH 핸들러 추가)

**Interfaces:**
- Produces: `updateAircon(storeId, airconId, fields: { name?: string; brand?: string; model?: string | null; install_location?: string | null })`.
- Produces: PATCH route → BE `PATCH /dashboard/stores/{storeId}/aircons/{airconId}`.

- [ ] **Step 1: 클라이언트 함수**

`src/lib/api/index.ts` — `createAircon` input 타입에 `model`/`install_location` 추가:

```typescript
export async function createAircon(
  storeId: string,
  input: { name: string; brand: string; protocol: string; rated_kw: number; model?: string | null; install_location?: string | null }
) {
  return tempioFetch<BeAirconWithNodes["aircon"]>(`/dashboard/stores/${storeId}/aircons`, {
    method: "POST",
    body: JSON.stringify(input)
  });
}
```

`deleteAircon` 아래에 추가:

```typescript
export async function updateAircon(
  storeId: string,
  airconId: string,
  fields: { name?: string; brand?: string; model?: string | null; install_location?: string | null }
) {
  return tempioFetch<BeAirconWithNodes["aircon"]>(`/dashboard/stores/${storeId}/aircons/${airconId}`, {
    method: "PATCH",
    body: JSON.stringify(fields)
  });
}
```

- [ ] **Step 2: POST 라우트가 필드 forward**

`app/api/dashboard/stores/[storeId]/aircons/route.ts`의 body 타입과 `createAircon` 호출을 확장:

```typescript
  let body: { name?: string; brand?: string; protocol?: string; rated_kw?: number; model?: string | null; install_location?: string | null };
  // ... (기존 검증 유지) ...
  const result = await createAircon(storeId, {
    name: body.name ?? "",
    brand: body.brand ?? "",
    protocol: body.protocol ?? "TCL112AC",
    rated_kw: body.rated_kw,
    model: body.model ?? null,
    install_location: body.install_location ?? null,
  });
```

- [ ] **Step 3: PATCH 핸들러**

`app/api/dashboard/stores/[storeId]/aircons/[airconId]/route.ts`에 DELETE 아래로 추가 (파일 상단 import에 `updateAircon` 추가):

```typescript
export async function PATCH(request: Request, context: RouteContext) {
  const { response: authError } = await requireDashboardApiAuth();
  if (authError) return authError;

  const { storeId, airconId } = await context.params;
  let body: { name?: string; brand?: string; model?: string | null; install_location?: string | null };
  try {
    const parsed: unknown = await request.json();
    if (parsed === null || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("body must be an object");
    body = parsed;
  } catch {
    return NextResponse.json(
      { status: "error", error: { code: "INVALID_INPUT", message: "요청 본문이 올바른 JSON이 아닙니다." } },
      { status: 400 }
    );
  }

  const result = await updateAircon(storeId, airconId, body);

  if (result.status === "success") {
    return NextResponse.json({ status: "success", data: result.data }, { status: 200 });
  }
  return NextResponse.json(
    { status: "error", error: result.error },
    { status: httpStatusForErrorCode(result.error.code) }
  );
}
```

- [ ] **Step 4: 타입체크**

Run: `npm run typecheck` (또는 `npx tsc --noEmit`)
Expected: 통과.

- [ ] **Step 5: 커밋**

```bash
git add src/lib/api/index.ts "app/api/dashboard/stores/[storeId]/aircons/route.ts" "app/api/dashboard/stores/[storeId]/aircons/[airconId]/route.ts"
git commit -m "feat(tg-197): updateAircon client + PATCH route + create forwards model/location"
```

---

### Task 8: create 모달에 model/설치위치 필드

**Files:**
- Modify: `src/components/device-manage-section.tsx` (state, closeModal, 에어컨 추가 모달, handleAirconCreate)

**Interfaces:**
- Consumes: create POST route(Task 7)가 model/install_location을 받음.

- [ ] **Step 1: state 추가**

`airconRatedKw` state 선언(line ~43) 아래에 추가:

```typescript
  const [airconModel, setAirconModel] = useState("");
  const [airconInstallLocation, setAirconInstallLocation] = useState("");
```

`closeModal`(line ~52)의 리셋 블록에 추가:

```typescript
    setAirconModel("");
    setAirconInstallLocation("");
```

- [ ] **Step 2: handleAirconCreate가 필드 전송**

`handleAirconCreate`의 body(line ~122)에 추가:

```typescript
        body: JSON.stringify({
          name: airconLabel.trim(),
          brand: airconBrand,
          protocol: airconProtocol,
          rated_kw: airconRatedKw,
          model: airconModel.trim() || null,
          install_location: airconInstallLocation.trim() || null,
        }),
```

- [ ] **Step 3: 추가 모달에 입력 필드**

`modal?.type === "aircon"` 모달(line ~437)의 프로토콜 필드 아래, 정격소비전력 위/아래에 추가:

```tsx
            <div className="modal-field">
              <label>모델명 (선택)</label>
              <input type="text" value={airconModel} onChange={(e) => setAirconModel(e.target.value)} placeholder="예: AP-2024" />
            </div>
            <div className="modal-field">
              <label>설치 위치 (선택)</label>
              <input type="text" value={airconInstallLocation} onChange={(e) => setAirconInstallLocation(e.target.value)} placeholder="예: 홀 남측 벽면" />
            </div>
```

- [ ] **Step 4: 타입체크 + 실동작**

Run: `npm run typecheck`
그리고 대시보드에서 에어컨 추가 → 모델/설치위치 입력 → 등록 → 목록/상세에 반영되는지 확인(BE 기동 상태).
Expected: 값이 저장되고 새로고침 후에도 유지.

- [ ] **Step 5: 커밋**

```bash
git add src/components/device-manage-section.tsx
git commit -m "feat(tg-197): aircon create modal model/install_location fields"
```

---

### Task 9: edit 모달 활성화 (model/설치위치 + handleAirconEdit)

**Files:**
- Modify: `src/components/device-manage-section.tsx` (ModalState, edit 버튼 onClick, handleAirconEdit, edit 모달 JSX)

**Interfaces:**
- Consumes: `updateAircon` PATCH route(Task 7), `AirconListItem.model/install_location`(Task 6).

- [ ] **Step 1: ModalState 확장**

`edit-aircon` variant(line ~26)에 필드 추가:

```typescript
  | { type: "edit-aircon"; airconId: string; currentLabel: string; currentBrand: string; currentModel: string | null; currentInstallLocation: string | null }
```

- [ ] **Step 2: edit 버튼이 model/위치 prefill**

에어컨 카드의 edit 버튼 onClick(line ~323)에 추가:

```tsx
                        onClick={(e) => {
                          e.stopPropagation();
                          setAirconLabel(ac.label);
                          setAirconBrand(ac.brand);
                          setAirconModel(ac.model ?? "");
                          setAirconInstallLocation(ac.install_location ?? "");
                          setModal({ type: "edit-aircon", airconId: ac.id, currentLabel: ac.label, currentBrand: ac.brand, currentModel: ac.model, currentInstallLocation: ac.install_location });
                        }}
```

- [ ] **Step 3: handleAirconEdit 구현**

빈 `handleAirconEdit`(line ~144~145) 교체:

```typescript
  const handleAirconEdit = async () => {
    if (modal?.type !== "edit-aircon") return;
    if (!airconLabel.trim()) return;
    setIsSubmitting(true);
    setModalError(null);
    try {
      const res = await fetch(`/api/dashboard/stores/${storeId}/aircons/${modal.airconId}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          name: airconLabel.trim(),
          brand: airconBrand,
          model: airconModel.trim() || null,
          install_location: airconInstallLocation.trim() || null,
        }),
      });
      const json = (await res.json()) as { status: string; error?: { message: string } };
      if (json.status === "success") {
        showToast(`에어컨 "${airconLabel}" 수정 완료`);
        closeModal();
        router.refresh();
      } else {
        setModalError(json.error?.message ?? "에어컨 수정에 실패했습니다.");
      }
    } catch {
      setModalError("네트워크 오류가 발생했습니다.");
    } finally {
      setIsSubmitting(false);
    }
  };
```

- [ ] **Step 4: edit 모달 JSX — 필드 추가 + 저장 활성화**

`modal?.type === "edit-aircon"` 모달(line ~476)에서:
- 브랜드 필드 아래에 model/설치위치 입력 추가:
  ```tsx
            <div className="modal-field">
              <label>모델명 (선택)</label>
              <input type="text" value={airconModel} onChange={(e) => setAirconModel(e.target.value)} placeholder="예: AP-2024" />
            </div>
            <div className="modal-field">
              <label>설치 위치 (선택)</label>
              <input type="text" value={airconInstallLocation} onChange={(e) => setAirconInstallLocation(e.target.value)} placeholder="예: 홀 남측 벽면" />
            </div>
  ```
- 저장 버튼(line ~494)에서 `disabled title="백엔드 연동 준비 중"` 제거하고 활성 핸들러 연결:
  ```tsx
              <button type="button" className="button" onClick={handleAirconEdit} disabled={!airconLabel.trim() || isSubmitting}>저장</button>
  ```
- 그 아래 `<p className="caption">* 라벨/브랜드 수정은 백엔드 연동 준비 중입니다.</p>` 줄(line ~496) 삭제.

- [ ] **Step 5: 타입체크 + 실동작**

Run: `npm run typecheck`
그리고 대시보드에서 에어컨 수정 → 라벨/브랜드/모델/설치위치 변경 → 저장 → 반영 확인. 같은 매장 내 중복 이름으로 변경 시 409 에러 메시지 노출 확인.
Expected: 정상 저장, 중복 이름은 에러 토스트/메시지.

- [ ] **Step 6: 커밋**

```bash
git add src/components/device-manage-section.tsx
git commit -m "feat(tg-197): activate aircon edit modal (name/brand/model/location PATCH)"
```

**[게이트 B — 프론트 사용자 검사]** 전체 플로우(등록→수정→중복이름 거부→삭제)를 사용자가 실제 대시보드에서 확인.

---

## Self-Review 결과

- **Spec 커버리지:** BE Update endpoint(Task 1–5) ✅, 응답 model 노출(Task 5) ✅, create 폼 필드(Task 8) ✅, edit 활성화(Task 9) ✅, create forward 누락 버그 동시 수정(Task 7) ✅. null 의미론/이름중복409/소유권 — 전 계층 반영 ✅.
- **가정/리스크:** (1) `PostgresDeviceRepository` 생성자·URL prefix·`DashboardAdminSession` 시그니처는 기존 `test_dashboard_aircon_name_conflict.py`에서 실값 복사(플랜에 명시). (2) 프론트 `list_aircons`는 raw `AirconWithNodes` 반환이라 `item.aircon.model`이 실제로 내려오는지 Task 6 실동작에서 확인 — 안 내려오면 BE list 직렬화 점검 필요(도메인 Aircon에 model 있으므로 내려올 것). (3) `npm run typecheck` 스크립트명은 repo에서 확인 후 대체.
- **타입 일관성:** `update_aircon(aircon_id, fields: dict)` / `AirconService.update(store_id, aircon_id, fields)` / `UpdateAirconUsecase.execute(store_id, aircon_id, fields)` / 프론트 `updateAircon(storeId, airconId, fields)` — 시그니처 일관 ✅.
