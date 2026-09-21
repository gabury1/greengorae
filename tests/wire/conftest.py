"""wire 스냅샷 테스트 공용 배선.

목적: 지금 API가 실제로 내보내는 **응답 바이트**를 파일로 박제해두고, 이후 리팩터가
그 바이트를 건드렸는지 대조할 기준면을 만든다.

왜 dict 비교가 아니라 바이트 비교인가:
`app/common/response.py:success()`가 `JSONResponse`를 직접 반환한다. FastAPI는 핸들러가
`Response` 객체를 돌려주면 `response_model` 검증·직렬화를 통째로 건너뛴다 — 즉 라우터에
`response_model=X`가 선언돼 있어도 그 경로에선 런타임에 안 돈다. 그래서 타입 선언으로는
아래가 하나도 안 잡힌다:
    필드 순서 · null vs 필드 생략 · datetime 포맷(+00:00 vs Z) · UUID 대소문자 ·
    봉투 모양 · 1 vs 1.0
`resp.json()`으로 파싱해 dict로 비교하면 이것들이 전부 날아간다. 그래서 여기선
`resp.content.decode()` 문자열을 그대로 저장하고 문자열로 대조한다.

결정론: 응답에 들어가는 값은 전부 아래 상수와 stub이 고정한다. 실행할 때마다 달라지는
것은 에러 envelope의 `timestamp`뿐인데(`error_handler._error_body`가 `datetime.now`를
직접 부른다 — `app/common/clock.utc_now`를 경유하지 않는다), 그건 `_freeze_error_clock`
autouse fixture가 못박는다.

스냅샷 기록: `UPDATE_WIRE_SNAPSHOTS=1 uv run pytest tests/wire`.
평소엔 스냅샷 파일이 없으면 통과가 아니라 실패다(조용히 비는 것을 막는다).
"""

from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import (
    get_api_key_verifier,
    get_bearer_token,
    get_current_session,
    get_current_settings_session,
    get_dashboard_admin_session,
    get_required_api_key_verifier,
)
from app.common.error import error_handler as error_handler_module
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.external.dashboard_auth import DashboardSession

SNAPSHOT_DIR = Path(__file__).parent / "__snapshots__"
UPDATE_ENV = "UPDATE_WIRE_SNAPSHOTS"

# ---------------------------------------------------------------------------
# 고정 상수 — 응답에 들어가는 모든 값의 단일 출처. 여기 밖에서 uuid4()/now()를 부르면
# 스냅샷이 매 실행마다 달라져 기준면 역할을 못 한다.
# ---------------------------------------------------------------------------

STORE_ID = "019700aa-0000-7000-8000-000000000001"
MEMBER_ID = "019700aa-0000-7000-8000-000000000002"
MEMBERSHIP_ID = "019700aa-0000-7000-8000-000000000003"
AIRCON_ID = "019700aa-0000-7000-8000-000000000011"
HUB_ID = "019700aa-0000-7000-8000-000000000012"
OLD_HUB_ID = "019700aa-0000-7000-8000-000000000013"  # 이동 응답 스냅샷 전용(최종 검수 지적 1번)
SENSOR_NODE_ID = "019700aa-0000-7000-8000-000000000021"
IR_NODE_ID = "019700aa-0000-7000-8000-000000000022"
WORK_ORDER_ID = "019700aa-0000-7000-8000-000000000031"
ZONE_ID = "019700aa-0000-7000-8000-000000000041"

STORE_UUID = UUID(STORE_ID)
MEMBER_UUID = UUID(MEMBER_ID)
MEMBERSHIP_UUID = UUID(MEMBERSHIP_ID)
AIRCON_UUID = UUID(AIRCON_ID)
HUB_UUID = UUID(HUB_ID)
OLD_HUB_UUID = UUID(OLD_HUB_ID)
SENSOR_NODE_UUID = UUID(SENSOR_NODE_ID)
IR_NODE_UUID = UUID(IR_NODE_ID)
WORK_ORDER_UUID = UUID(WORK_ORDER_ID)
ZONE_UUID = UUID(ZONE_ID)

# 고정 시각. DT_ISO는 str 타입 필드에 그대로 담기는 값 —
# 실제 어댑터(row_converters._iso_or_none)가 datetime.isoformat()을 쓰므로 "+00:00" 형태다.
DT = datetime(2026, 7, 1, 12, 0, 0, tzinfo=timezone.utc)
DT_ISO = "2026-07-01T12:00:00+00:00"
DT2 = datetime(2026, 7, 2, 3, 4, 5, tzinfo=timezone.utc)
DT2_ISO = "2026-07-02T03:04:05+00:00"

ADMIN_SESSION = DashboardSession(member_id=MEMBER_ID, email="admin@example.com", is_platform_admin=True)
MOBILE_SESSION = MobileSession(
    member_id=MEMBER_ID,
    store_id=STORE_ID,
    store_role="owner",
    auth_me_data={
        "member": {
            "id": MEMBER_ID,
            "email": "owner@example.com",
            "display_name": "홍길동",
            "provider": "kakao",
        },
        "store": {"id": STORE_ID, "name": "본죽 안양성원점", "address": "경기도 안양시 ..."},
        "membership": {"role": "owner", "status": "active"},
    },
)


# ---------------------------------------------------------------------------
# 결정론 고정 — 에러 envelope의 timestamp
# ---------------------------------------------------------------------------


class _FrozenDatetime:
    """`error_handler` 모듈이 보는 datetime 대역. now()만 고정하면 된다."""

    @staticmethod
    def now(tz=None) -> datetime:
        return DT if tz is None else DT.astimezone(tz)


@pytest.fixture(autouse=True)
def _freeze_error_clock(monkeypatch):
    # 4xx/5xx envelope은 datetime.now(timezone.utc).isoformat()을 넣는다.
    # 프로덕션 코드를 고치지 않고 모듈이 바라보는 이름만 잠깐 갈아끼운다.
    monkeypatch.setattr(error_handler_module, "datetime", _FrozenDatetime)


# ---------------------------------------------------------------------------
# 앱 / 클라이언트
# ---------------------------------------------------------------------------


@pytest.fixture
def wire_app() -> FastAPI:
    """DB·MQTT 없이 라우터만 세운 앱.

    `app/main.py`와 다른 점은 두 가지다: lifespan(컨테이너 조립)이 없고,
    RequestIdMiddleware가 없다. 둘 다 응답 **본문**에는 손대지 않는다
    (미들웨어는 헤더만 붙인다).
    인증 게이트는 전부 여기서 fake로 덮는다 — 스냅샷 대상은 인증이 아니라 본문이다.
    """
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api_v1_router)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN_SESSION
    app.dependency_overrides[get_current_session] = lambda: MOBILE_SESSION
    app.dependency_overrides[get_current_settings_session] = lambda: MOBILE_SESSION
    app.dependency_overrides[get_bearer_token] = lambda: "wire-access-token"
    app.dependency_overrides[get_api_key_verifier] = lambda: None
    app.dependency_overrides[get_required_api_key_verifier] = lambda: None
    return app


@pytest.fixture
def client(wire_app: FastAPI) -> TestClient:
    # raise_server_exceptions=False — 500 envelope도 응답 바이트로 받아 박제할 수 있게.
    return TestClient(wire_app, raise_server_exceptions=False)


# ---------------------------------------------------------------------------
# stub 유스케이스
# ---------------------------------------------------------------------------


class StubUsecase:
    """`execute(...)`를 고정값으로 대답하는 동기 유스케이스 대역."""

    def __init__(self, result=None, *, raises: BaseException | None = None):
        self.result = result
        self.raises = raises
        self.calls: list[tuple] = []

    def execute(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self.raises is not None:
            raise self.raises
        return self.result


class AsyncStubUsecase(StubUsecase):
    """async 라우터가 `await usecase.execute(...)` 하는 자리용."""

    async def execute(self, *args, **kwargs):  # type: ignore[override]
        self.calls.append((args, kwargs))
        if self.raises is not None:
            raise self.raises
        return self.result


def bind(app: FastAPI, dependency, value) -> None:
    """FastAPI 의존성 provider를 고정 인스턴스로 갈아끼운다."""
    app.dependency_overrides[dependency] = lambda: value


def stub(app: FastAPI, dependency, result=None, *, raises: BaseException | None = None) -> StubUsecase:
    usecase = StubUsecase(result, raises=raises)
    bind(app, dependency, usecase)
    return usecase


def astub(app: FastAPI, dependency, result=None, *, raises: BaseException | None = None) -> AsyncStubUsecase:
    usecase = AsyncStubUsecase(result, raises=raises)
    bind(app, dependency, usecase)
    return usecase


# ---------------------------------------------------------------------------
# 스냅샷 대조
# ---------------------------------------------------------------------------


def assert_wire(name: str, response, *, status_code: int = 200) -> None:
    """응답 바이트를 `__snapshots__/<name>.json`과 **문자열 그대로** 대조한다.

    파싱하지 않는 것이 핵심이다 — 파싱하는 순간 필드 순서·1 vs 1.0·키 생략 여부가
    사라져서 리팩터가 그것들을 바꿔도 초록으로 통과한다.
    """
    assert response.status_code == status_code, response.text
    body = response.content.decode("utf-8")
    path = SNAPSHOT_DIR / f"{name}.json"

    if os.environ.get(UPDATE_ENV) == "1":
        SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding="utf-8")
        return

    if not path.exists():
        pytest.fail(
            f"wire 스냅샷이 없다: {path}\n최초 기록: UPDATE_WIRE_SNAPSHOTS=1 uv run pytest tests/wire"
        )

    expected = path.read_text(encoding="utf-8")
    assert body == expected, (
        f"wire 응답이 스냅샷과 다르다: {path}\n--- 스냅샷 ---\n{expected}\n--- 지금 ---\n{body}"
    )
