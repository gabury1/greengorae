"""에러 핸들러 envelope 테스트.

FE가 같은 HTTP status의 에러(예: 409 허브중복 vs 409 노드중복)를 구분하려면
머신리더블 code 필드가 필요하다. 한국어 message 문자열 매칭은 문구 변경에 깨진다.
"""

from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from pydantic import BaseModel

from app.common.error.app_exception import AppException
from app.common.error.error_handler import register_error_handlers
from app.common.error.errorcode.dashboard_error_code import DashboardErrorCode


def build_test_client() -> TestClient:
    app = FastAPI()
    register_error_handlers(app)

    @app.get("/raise-app-exception")
    async def raise_app_exception():
        raise AppException(DashboardErrorCode.HUB_ALREADY_REGISTERED)

    @app.get("/raise-http-exception")
    async def raise_http_exception():
        raise HTTPException(status_code=404, detail="not found")

    class Payload(BaseModel):
        count: int

    @app.post("/validate")
    async def validate(payload: Payload):
        return {"ok": True}

    @app.get("/raise-unexpected")
    async def raise_unexpected():
        raise RuntimeError("boom")

    return TestClient(app, raise_server_exceptions=False)


def test_app_exception_carries_symbolic_code():
    client = build_test_client()

    response = client.get("/raise-app-exception")

    assert response.status_code == 409
    body = response.json()
    assert body["code"] == "HUB_ALREADY_REGISTERED"
    assert body["status"] == 409
    assert body["message"] == "이미 매장에 등록된 허브입니다"


def test_http_exception_carries_status_name_code():
    client = build_test_client()

    response = client.get("/raise-http-exception")

    assert response.status_code == 404
    assert response.json()["code"] == "NOT_FOUND"


def test_validation_error_carries_code():
    client = build_test_client()

    response = client.post("/validate", json={"count": "not-a-number"})

    assert response.status_code == 422
    body = response.json()
    assert body["code"] == "VALIDATION_ERROR"
    # 필드별 요약만 노출 — pydantic raw 덤프(input=..., 객체 repr)는 미노출
    assert body["message"].startswith("body.count: ")
    assert "input=" not in body["message"]
    assert "ValidationError" not in body["message"]


def test_validation_error_message_summarizes_missing_field():
    client = build_test_client()

    response = client.post("/validate", json={})

    assert response.status_code == 422
    assert response.json()["message"] == "body.count: Field required"


def test_validation_error_message_joins_multiple_errors_without_raw_input_log(caplog):
    """여러 필드 오류는 '; '로 연결하고, raw request input은 서버 로그에도 남기지 않는다."""
    import logging

    from pydantic import BaseModel

    app = FastAPI()
    register_error_handlers(app)

    class MultiPayload(BaseModel):
        count: int
        name: str

    @app.post("/validate-multi")
    async def validate_multi(payload: MultiPayload):
        return {"ok": True}

    client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level(logging.WARNING):
        response = client.post("/validate-multi", json={})

    assert response.status_code == 422
    message = response.json()["message"]
    assert message == "body.count: Field required; body.name: Field required"
    assert "'input':" not in caplog.text


def test_validation_error_does_not_log_social_login_credential(caplog):
    """Provider credential 원문은 validation 실패 로그에도 남기지 않는다."""
    import logging

    from app.common.dependencies import get_social_login_usecase
    from app.core.adapters.inbound.auth_router import auth_router

    app = FastAPI()
    register_error_handlers(app)
    app.include_router(auth_router)
    app.dependency_overrides[get_social_login_usecase] = lambda: object()
    client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level(logging.WARNING):
        response = client.post(
            "/auth/social-login",
            json={
                "provider": "google",
                "credential_type": "invalid_type",
                "credential": "raw-google-id-token",
                "raw_nonce": None,
            },
        )

    assert response.status_code == 422
    assert "raw-google-id-token" not in caplog.text


def test_unexpected_error_carries_code():
    client = build_test_client()

    response = client.get("/raise-unexpected")

    assert response.status_code == 500
    assert response.json()["code"] == "INTERNAL_ERROR"


def test_4xx_app_exception_logs_warning_without_traceback(caplog):
    """B-d: 4xx는 기대된 거부 — ERROR/traceback 없이 WARNING으로 코드·메시지만."""
    import logging

    client = build_test_client()

    with caplog.at_level(logging.WARNING, logger="app.common.error.error_handler"):
        response = client.get("/raise-app-exception")

    assert response.status_code == 409
    handler_records = [r for r in caplog.records if r.name == "app.common.error.error_handler"]
    assert [r for r in handler_records if r.levelno >= logging.ERROR] == []
    warnings = [r for r in handler_records if r.levelno == logging.WARNING]
    assert len(warnings) == 1
    assert warnings[0].exc_info is None  # traceback 없음
    assert "HUB_ALREADY_REGISTERED" in warnings[0].getMessage()
    assert "이미 매장에 등록된 허브입니다" in warnings[0].getMessage()
    assert "Traceback" not in caplog.text


def test_5xx_app_exception_logs_error_with_traceback(caplog):
    """B-d: 500+는 운영 이슈 — ERROR 레벨 + traceback 유지."""
    import logging

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from app.common.error.errorcode.infra_error_code import InfraErrorCode

    app = FastAPI()
    register_error_handlers(app)

    @app.get("/raise-503")
    async def raise_503():
        raise AppException(InfraErrorCode.MQTT_NOT_CONNECTED)

    client = TestClient(app, raise_server_exceptions=False)

    with caplog.at_level(logging.WARNING, logger="app.common.error.error_handler"):
        response = client.get("/raise-503")

    assert response.status_code == 503
    errors = [
        r for r in caplog.records
        if r.name == "app.common.error.error_handler" and r.levelno >= logging.ERROR
    ]
    assert len(errors) == 1
    assert errors[0].exc_info is not None  # traceback 포함
    assert "Traceback" in caplog.text
