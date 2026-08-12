"""에어컨 등록 감사가 **누가 했는지**를 남기는지 재는 그물.

왜 재나: 유즈케이스가 감사 로그를 발행하면서 주석에 *"누가 어떤 장비를 등록했는지 추적
      가능하게 한다"* 고 적어 뒀는데, **payload 에 행위자가 없었다.** 라우터가 세션을
      `_admin`(밑줄 = 안 쓴다)으로 받아 버려서 유즈케이스에 오지도 않았다.
      주석이 자기가 못 하는 일을 한다고 적어 둔 자리다.

NOTE 라우터 관통까지 함께 잰다. `tests/wire/` 는 유즈케이스를 stub 으로 갈아끼우고 그 stub 이
   아무 인자나 받으므로, 라우터가 세션을 안 넘겨도 그쪽은 초록으로 남는다(2026-08-04 에
   device 쪽에서 뮤테이션으로 확인한 구멍이다).
"""

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.domain.models.auth.values.session import DashboardSession

ADMIN = DashboardSession(member_id="admin-77", email="a@example.com", is_platform_admin=True)


def audit_records(caplog, event: str) -> list:
    return [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


def test_등록_감사가_행위자를_이름으로_댄다(caplog, create_aircon_usecase, fake_store_queries):
    store_id = uuid4()
    fake_store_queries.stores.add(store_id)

    with caplog.at_level("INFO"):
        create_aircon_usecase.execute(
            admin=ADMIN,
            store_id=store_id,
            name="홀 에어컨",
            brand="WINIA",
            protocol="TCL112AC",
            rated_kw=Decimal("2.5"),
        )

    records = audit_records(caplog, "aircon_created")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id, f"행위자가 없다 (payload={payload})"
    assert payload["store_id"] == str(store_id)


def test_라우터가_세션을_유즈케이스까지_넘긴다(caplog, create_aircon_usecase, fake_store_queries):
    """라우트부터 감사까지 한 줄로 관통해서 잰다 — wire 가 못 보는 자리다."""
    store_id = uuid4()
    fake_store_queries.stores.add(store_id)

    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(create_aircon_usecase=create_aircon_usecase)
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level("INFO"):
        response = client.post(
            f"/api/v1/dashboard/stores/{store_id}/aircons",
            json={
                "name": "홀 에어컨",
                "brand": "WINIA",
                "protocol": "TCL112AC",
                "rated_kw": "2.5",
            },
        )

    assert response.status_code == 200, response.text[:200]
    records = audit_records(caplog, "aircon_created")
    assert len(records) == 1, "라우트를 지났는데 감사가 안 남았다"
    assert records[0]._obs["payload"]["member_id"] == ADMIN.member_id
