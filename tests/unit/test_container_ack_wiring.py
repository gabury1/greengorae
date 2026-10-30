"""컨테이너 배선 — 옛 구독기의 `on_ack` 이 `CommandAckService.process_ack` 에 꽂혔는가.

ACK 정착은 발행을 모르는 `CommandAckService` 가 진다. 저장 워커도 같은 서비스를 쓰므로
옛 길이 다른 본문을 부르면 규칙이 두 벌이 된다.

DB 없이 돈다: `PostgresSchemaReadiness.verify_ready` 를 no-op 으로 막는다(다른 컨테이너
테스트와 같은 방식).
"""

from __future__ import annotations

from app.common.config import Settings
from app.common.container import build_app_container
from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness
from app.core.domain.services.device.command_ack_service import CommandAckService


def test_the_old_subscriber_settles_acks_through_the_ack_service(monkeypatch):
    monkeypatch.setattr(PostgresSchemaReadiness, "verify_ready", lambda self: None)
    settings = Settings(
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        invite_code_hash_secret="test-invite-secret",
        jwt_secret_key="test-jwt-secret",
    )

    container = build_app_container(settings)

    callback = container.subscriber._ack_callback
    assert isinstance(callback.__self__, CommandAckService)
    assert callback.__func__ is CommandAckService.process_ack
