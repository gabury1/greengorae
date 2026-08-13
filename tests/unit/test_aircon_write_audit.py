"""에어컨 쓰기 셋이 **누가 했는지**를 똑같이 남기는지 재는 그물.

왜 셋을 함께 재나: 등록만 감사가 있고 수정·삭제가 없으면 감사가 반쪽이다 — "이 에어컨에
      무슨 일이 있었나" 를 물었을 때 태어난 것만 보이고 바뀌고 사라진 것은 안 보인다.
      대칭이 깨진 감사는 있으나마나라 셋을 한 자리에서 잰다.

NOTE 라우터 관통까지 함께 잰다. `tests/wire/` 는 유즈케이스를 stub 으로 갈아끼우고 그 stub
   이 아무 인자나 받으므로, 라우터가 세션을 안 넘겨도 그쪽은 초록으로 남는다.
"""

from decimal import Decimal
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_dashboard_admin_session
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.domain.models.auth.values.session import DashboardSession

ADMIN = DashboardSession(member_id="admin-99", email="a@example.com", is_platform_admin=True)


def audit_records(caplog, event: str) -> list:
    return [r for r in caplog.records if getattr(r, "_obs", {}).get("event") == event]


@pytest.fixture
def seeded(create_aircon_usecase, fake_store_queries, caplog):
    """감사를 재기 전에 에어컨 한 대를 만들어 둔다."""
    store_id = uuid4()
    fake_store_queries.stores.add(store_id)
    aircon = create_aircon_usecase.execute(
        admin=ADMIN,
        store_id=store_id,
        name="홀 에어컨",
        brand="WINIA",
        protocol="TCL112AC",
        rated_kw=Decimal("2.5"),
    )
    caplog.clear()  # 등록 감사는 여기 관심이 아니다
    return store_id, aircon.id


def test_수정이_행위자와_바꾼_것을_남긴다(seeded, update_aircon_usecase, caplog):
    store_id, aircon_id = seeded

    with caplog.at_level("INFO"):
        update_aircon_usecase.execute(admin=ADMIN, store_id=store_id, aircon_id=aircon_id, name="홀 A")

    records = audit_records(caplog, "aircon_updated")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id
    assert payload["aircon_id"] == str(aircon_id)
    # 무엇을 바꿨는지가 없으면 "수정됨" 만 남아 사후 추적이 안 된다.
    assert payload["changed"] == ["name"]


def test_삭제가_행위자와_딸려_해제된_노드_수를_남긴다(seeded, delete_aircon_usecase, caplog):
    store_id, aircon_id = seeded

    with caplog.at_level("INFO"):
        delete_aircon_usecase.execute(ADMIN, store_id, aircon_id)

    records = audit_records(caplog, "aircon_deleted")
    assert len(records) == 1
    payload = records[0]._obs["payload"]
    assert payload["member_id"] == ADMIN.member_id
    assert payload["aircon_id"] == str(aircon_id)
    # 삭제는 노드 해제를 동반한다 — 몇 개가 딸려 풀렸는지가 그 사건의 크기다.
    assert payload["unpaired_nodes"] == 0


def test_쓰기_셋이_같은_모양으로_남긴다(seeded, update_aircon_usecase, delete_aircon_usecase, caplog):
    """등록·수정·삭제가 같은 키를 싣는지 — 대칭이 깨지면 감사를 한 축으로 못 읽는다."""
    store_id, aircon_id = seeded

    with caplog.at_level("INFO"):
        update_aircon_usecase.execute(admin=ADMIN, store_id=store_id, aircon_id=aircon_id, name="홀 A")
        delete_aircon_usecase.execute(ADMIN, store_id, aircon_id)

    common = {"member_id", "store_id", "aircon_id"}
    for event in ("aircon_updated", "aircon_deleted"):
        payload = audit_records(caplog, event)[0]._obs["payload"]
        assert common <= set(payload), f"{event} 에 공통 키가 빠졌다: {sorted(payload)}"


@pytest.mark.parametrize("method,suffix,body", [("patch", "", {"name": "홀 A"}), ("delete", "", None)])
def test_라우터가_세션을_유즈케이스까지_넘긴다(
    method, suffix, body, seeded, update_aircon_usecase, delete_aircon_usecase, caplog
):
    """라우트부터 감사까지 관통해서 잰다 — wire 가 못 보는 자리다."""
    store_id, aircon_id = seeded

    app = FastAPI()
    app.include_router(api_v1_router)
    register_error_handlers(app)
    app.state.container = SimpleNamespace(
        update_aircon_usecase=update_aircon_usecase,
        delete_aircon_usecase=delete_aircon_usecase,
    )
    app.dependency_overrides[get_dashboard_admin_session] = lambda: ADMIN
    client = TestClient(app, raise_server_exceptions=False)

    path = f"/api/v1/dashboard/stores/{store_id}/aircons/{aircon_id}{suffix}"
    with caplog.at_level("INFO"):
        response = getattr(client, method)(path, **({"json": body} if body else {}))

    assert response.status_code == 200, response.text[:200]
    event = "aircon_updated" if method == "patch" else "aircon_deleted"
    records = audit_records(caplog, event)
    assert len(records) == 1, "라우트를 지났는데 감사가 안 남았다"
    assert records[0]._obs["payload"]["member_id"] == ADMIN.member_id
