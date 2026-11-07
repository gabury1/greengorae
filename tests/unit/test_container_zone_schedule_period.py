"""컨테이너 배선 — 앱 안 틱의 usecase 가 틱 주기를 그대로 「한 주기」로 받는가.

주기가 틱 간격보다 짧으면 앱 안 틱이 제 경계를 오래된 버킷으로 보고 버린다. 그러면 시간표가
하나도 안 나간다. DB 없이 돈다: `PostgresSchemaReadiness.verify_ready` 를 no-op 으로 막는다
(다른 컨테이너 테스트와 같은 방식).
"""

from __future__ import annotations

from datetime import timedelta

from app.common.config import Settings
from app.common.container import build_app_container
from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness


def test_the_in_app_tick_usecase_takes_the_tick_interval_as_its_period(monkeypatch):
    monkeypatch.setattr(PostgresSchemaReadiness, "verify_ready", lambda self: None)
    settings = Settings(
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        invite_code_hash_secret="test-invite-secret",
        jwt_secret_key="test-jwt-secret",
        zone_schedule_tick_seconds=120,
    )

    container = build_app_container(settings)

    assert container.zone_schedule_tick.usecase.period == timedelta(seconds=120)
