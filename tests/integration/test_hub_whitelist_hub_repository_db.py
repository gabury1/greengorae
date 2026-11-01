"""`HubRepository.record_whitelist_report` — 실 DB 통합 테스트.

`hubs.whitelist_report`·`whitelist_reported_at` 은 `HubRow` 에 선언돼 있지 않다
(`orm/device.py` 의 `HubRow` NOTE 참조) — 그래서 이 슬롯은 `HubRow.__table__` 이 아니라
`sqlalchemy.table()`/`column()` 으로 만든 전용 Core 표현을 쓴다(구현 파일 모듈 하단
`_hubs_whitelist_columns`, raw `text()` 는 이 레포에서 금지돼 있다 — C-1e 래칫). 여기서
재는 것은 그 표현으로 나가는 UPDATE 가 실제로 도는가다.

로컬 Postgres 가 없으면 skip. 가드 계약은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import (
    PostgresHubRepository,
)

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

STORE_ID = UUID("019701ce-0000-7000-8000-0000001b0001")
HUB_ID = UUID("019701ce-0000-7000-8000-0000001b0002")
HUB_MAC = "AA:22:00:00:00:01"


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL, required_tables={"hubs": "20260921_0003_add_hub_whitelist_report"}
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '화이트리스트 허브저장소 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        seed_devices(conn, (HUB_MAC, "HUB"))
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, :store_id, '허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": HUB_MAC},
        )


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        purge_devices(conn, HUB_MAC)
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _repo(engine) -> PostgresHubRepository:
    return PostgresHubRepository(sessionmaker(engine))


def _stored(engine) -> dict:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text("select whitelist_report, whitelist_reported_at from hubs where id = :id"),
                {"id": str(HUB_ID)},
            )
            .mappings()
            .one()
        )
    return dict(row)


def test_writes_the_report_and_observed_at(engine):
    repo = _repo(engine)
    observed_at = datetime(2026, 9, 21, 12, 0, 0, tzinfo=timezone.utc)
    report = {"phase": "applied_saved", "capacity": 12, "applied_addresses": ["44:b1:76:17:0d:2a"]}

    repo.record_whitelist_report(hub_id=HUB_ID, report=report, observed_at=observed_at)

    stored = _stored(engine)
    assert stored["whitelist_report"] == report
    assert stored["whitelist_reported_at"] == observed_at


def test_a_second_report_overwrites_the_first(engine):
    repo = _repo(engine)
    now = datetime.now(timezone.utc)
    repo.record_whitelist_report(hub_id=HUB_ID, report={"phase": "rejected"}, observed_at=now)

    repo.record_whitelist_report(hub_id=HUB_ID, report={"phase": "applied_saved"}, observed_at=now)

    assert _stored(engine)["whitelist_report"] == {"phase": "applied_saved"}


def test_an_older_report_does_not_overwrite_a_newer_one(engine):
    """큐는 순서를 약속하지 않는다 — 늦게 처리된 옛 보고(재배달 · 다른 워커)가 새 보고를 덮지 않는다."""
    repo = _repo(engine)
    newer = datetime(2026, 11, 1, 6, 0, 2, tzinfo=timezone.utc)
    older = datetime(2026, 11, 1, 6, 0, 1, tzinfo=timezone.utc)
    repo.record_whitelist_report(hub_id=HUB_ID, report={"phase": "applied_saved"}, observed_at=newer)

    repo.record_whitelist_report(hub_id=HUB_ID, report={"phase": "received"}, observed_at=older)

    stored = _stored(engine)
    assert stored["whitelist_report"] == {"phase": "applied_saved"}
    assert stored["whitelist_reported_at"] == newer


def test_a_newer_report_overwrites_an_older_one(engine):
    repo = _repo(engine)
    older = datetime(2026, 11, 1, 6, 0, 1, tzinfo=timezone.utc)
    newer = datetime(2026, 11, 1, 6, 0, 2, tzinfo=timezone.utc)
    repo.record_whitelist_report(hub_id=HUB_ID, report={"phase": "received"}, observed_at=older)

    repo.record_whitelist_report(hub_id=HUB_ID, report={"phase": "applied_saved"}, observed_at=newer)

    stored = _stored(engine)
    assert stored["whitelist_report"] == {"phase": "applied_saved"}
    assert stored["whitelist_reported_at"] == newer


def test_an_unknown_top_level_shape_is_stored_verbatim(engine):
    """강한 스키마 검증이 없다 — 계약에 없는 phase·필드도 그대로 저장된다."""
    repo = _repo(engine)
    report = {"phase": "busy_update", "unknown_field": 1}

    repo.record_whitelist_report(hub_id=HUB_ID, report=report, observed_at=datetime.now(timezone.utc))

    assert _stored(engine)["whitelist_report"] == report


def test_a_nonexistent_hub_is_a_silent_no_op(engine):
    """존재하지 않는 hub_id 는 0행 UPDATE 로 조용히 끝난다 — 예외를 안 던진다."""
    repo = _repo(engine)

    repo.record_whitelist_report(
        hub_id=UUID("00000000-0000-0000-0000-000000000000"),
        report={"phase": "applied_saved"},
        observed_at=datetime.now(timezone.utc),
    )  # 예외가 없으면 통과

    # 실제 허브 행은 안 건드려졌다.
    assert _stored(engine)["whitelist_report"] is None


class TestGetWhitelistReport:
    """`get_whitelist_report` — `record_whitelist_report` 의 R 짝."""

    def test_reads_back_what_was_just_recorded(self, engine):
        repo = _repo(engine)
        observed_at = datetime(2026, 9, 21, 12, 0, 0, tzinfo=timezone.utc)
        report = {"phase": "applied_saved", "capacity": 12, "applied_addresses": ["44:b1:76:17:0d:2a"]}
        repo.record_whitelist_report(hub_id=HUB_ID, report=report, observed_at=observed_at)

        got_report, got_observed_at = repo.get_whitelist_report(hub_id=HUB_ID)

        assert got_report == report
        assert got_observed_at == observed_at

    def test_a_hub_that_never_reported_returns_none_none(self, engine):
        repo = _repo(engine)

        got_report, got_observed_at = repo.get_whitelist_report(hub_id=HUB_ID)

        assert (got_report, got_observed_at) == (None, None)

    def test_a_nonexistent_hub_returns_none_none(self, engine):
        repo = _repo(engine)

        got_report, got_observed_at = repo.get_whitelist_report(
            hub_id=UUID("00000000-0000-0000-0000-000000000000")
        )

        assert (got_report, got_observed_at) == (None, None)
