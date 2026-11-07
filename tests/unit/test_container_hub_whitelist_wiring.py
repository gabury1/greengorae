"""컨테이너 배선 — `on_hub_whitelist_report` 이 운영 배선에 실제로 꽂혔는가.

`MqttSubscriber._hub_whitelist_report_callback` 이 `None` 이 아니라는 것과, 그 콜백을
실제로 불렀을 때 MAC→Hub 조회를 거쳐 `HubRepository.record_whitelist_report` 가
불린다는 것 **둘 다** 재야 "배선이 꽂혔다"가 증명된다 — `isinstance` 나 필드 존재만으로는
안 된다(그 필드가 여전히 빈 콜백일 수 있다).

DB 없이 돈다: `PostgresSchemaReadiness.verify_ready` 를 no-op 으로 막고(다른 컨테이너
테스트와 같은 방식), `PostgresHubRepository.find_by`/`record_whitelist_report` 를
몽키패치해 실제 세션을 열지 않는다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

import pytest

from app.common.config import Settings
from app.common.container import build_app_container
from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.domain.services.device.command_ack_service import CommandAckService


@pytest.fixture
def container(monkeypatch):
    monkeypatch.setattr(PostgresSchemaReadiness, "verify_ready", lambda self: None)
    settings = Settings(
        database_url="postgresql+psycopg://u:p@localhost:5432/db",
        invite_code_hash_secret="test-invite-secret",
        jwt_secret_key="test-jwt-secret",
    )
    return build_app_container(settings)


class TestOnHubWhitelistReportIsWiredInProduction:
    def test_the_subscriber_callback_slot_is_not_empty(self, container):
        assert container.subscriber._hub_whitelist_report_callback is not None, (
            "on_hub_whitelist_report 콜백이 안 꽂혀 있다 — 허브가 보고해도 아무것도 저장되지 않는다"
        )

    def test_calling_it_resolves_the_mac_and_records_the_report(self, container, monkeypatch):
        """MAC→Hub 조회 → `record_whitelist_report` 순서로 실제로 이어지는지 잰다."""
        hub_id = uuid4()
        found_calls: list[str] = []
        recorded_calls: list[tuple] = []

        def fake_find_by(self, *, mac_address: str, for_update: bool = False):
            found_calls.append(mac_address)

            class _Hub:
                id = hub_id

            return _Hub()

        def fake_record_whitelist_report(self, *, hub_id, report, observed_at):
            recorded_calls.append((hub_id, report, observed_at))

        monkeypatch.setattr(PostgresHubRepository, "find_by", fake_find_by)
        monkeypatch.setattr(PostgresHubRepository, "record_whitelist_report", fake_record_whitelist_report)
        acked_calls: list[tuple] = []
        monkeypatch.setattr(
            CommandAckService,
            "process_whitelist_report",
            lambda self, hub_id, report, *, now: acked_calls.append((hub_id, report, now)),
        )

        callback = container.subscriber._hub_whitelist_report_callback
        observed_at = datetime(2026, 9, 21, 12, 0, 0, tzinfo=timezone.utc)
        report = {"phase": "applied_saved", "capacity": 12}

        callback("AA:BB:CC:DD:EE:00", report, observed_at)

        assert found_calls == ["AA:BB:CC:DD:EE:00"]
        assert recorded_calls == [(hub_id, report, observed_at)]
        # 화이트리스트에는 ACK 가 없어, 보고에 실린 확정 revision 으로 SET_WHITELIST 행을 끝낸다
        assert acked_calls == [(hub_id, report, observed_at)]

    def test_an_unknown_hub_mac_is_silently_dropped(self, container, monkeypatch):
        """대장에 없는 허브의 보고는 `record_whitelist_report` 를 아예 안 부른다."""
        recorded_calls: list[tuple] = []

        monkeypatch.setattr(
            PostgresHubRepository, "find_by", lambda self, *, mac_address, for_update=False: None
        )
        monkeypatch.setattr(
            PostgresHubRepository,
            "record_whitelist_report",
            lambda self, *, hub_id, report, observed_at: recorded_calls.append((hub_id, report, observed_at)),
        )

        callback = container.subscriber._hub_whitelist_report_callback
        callback("AA:BB:CC:DD:EE:99", {"phase": "applied_saved"}, datetime.now(timezone.utc))

        assert recorded_calls == []
