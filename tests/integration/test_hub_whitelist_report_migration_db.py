"""`20260921_0003` 이 `hubs` 에 연 화이트리스트 보고 칸 둘 — 실 DB 통합 테스트.

`hubs.whitelist_report`(jsonb)·`hubs.whitelist_reported_at`(timestamptz)는 허브가 마지막으로
알려 온 상태의 **원문 스냅샷**이다(정본 문서 §3 D3) — 서버가 판정에 쓰는 정본이 아니라
사람이 볼 관측 칸이다. 그래서 여기서 재는 것은 셋뿐이다.

- **둘 다 nullable 이고 백필이 없다.** 기존 허브 행이 이 마이그레이션으로 안 깨진다 —
  두 칸 모두 `NULL` 그대로다.
- **CHECK(`ck_hubs_whitelist_report_is_object`)이 object 인지만 잰다.** 배열·문자열·숫자는
  거절하고 object 는 통과한다 — 강한 스키마 검증은 도메인(`HubWhitelistReport`)의 몫이라
  여기서 필드 모양까지 재지 않는다(정본 문서 §3 D3).
- **`NULL` 자체는 통과한다.** CHECK 가 `IS NULL OR` 를 잃으면 허브가 아직 한 번도 보고하지
  않은 상태(가장 흔한 상태)를 저장할 수 없게 되는데, 그 회귀는 거절만 재는 테스트로는 안
  보인다.

로컬 Postgres 가 떠 있을 때만 실행하고, 없으면 skip 한다. 가드 계약은
`tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

import json
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
HUB_MAC = "AA:BB:CC:DD:EE:F0"
HUB_ID = UUID("019701ce-0000-7000-8000-0000000f0e01")


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={"hubs": "20260921_0003_add_hub_whitelist_report"},
    )
    _cleanup(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from hubs where mac_address = :mac"), {"mac": HUB_MAC})
        purge_devices(conn, HUB_MAC)


def _insert_hub(conn, *, whitelist_report: dict | None = None) -> None:
    seed_devices(conn, (HUB_MAC, "HUB"))
    conn.execute(
        text(
            """
            insert into hubs (id, name, mac_address, firmware_version, whitelist_report)
            values (:id, :name, :mac, 'unknown', cast(:report as jsonb))
            """
        ),
        {
            "id": str(HUB_ID),
            "name": HUB_MAC,
            "mac": HUB_MAC,
            "report": json.dumps(whitelist_report) if whitelist_report is not None else None,
        },
    )


def test_existing_hub_row_survives_with_both_columns_null(engine) -> None:
    """기존 허브 행이 이 마이그레이션으로 안 깨진다 — 두 칸 다 NULL 로 그대로 선다."""
    with engine.begin() as conn:
        _insert_hub(conn)

    with engine.connect() as conn:
        stored = conn.execute(
            text("select whitelist_report, whitelist_reported_at from hubs where id = :id"),
            {"id": str(HUB_ID)},
        ).one()

    assert stored.whitelist_report is None
    assert stored.whitelist_reported_at is None


def test_a_json_object_is_accepted_and_round_trips(engine) -> None:
    """허브가 보내온 원문 그대로 저장되고 그대로 읽힌다."""
    report = {"phase": "applied_saved", "capacity": 12, "applied_addresses": ["44:b1:76:17:0d:2a"]}

    with engine.begin() as conn:
        _insert_hub(conn, whitelist_report=report)
        conn.execute(
            text("update hubs set whitelist_reported_at = now() where id = :id"),
            {"id": str(HUB_ID)},
        )

    with engine.connect() as conn:
        stored = conn.execute(
            text("select whitelist_report, whitelist_reported_at from hubs where id = :id"),
            {"id": str(HUB_ID)},
        ).one()

    assert stored.whitelist_report == report
    assert stored.whitelist_reported_at is not None


@pytest.mark.parametrize(
    "raw",
    [
        pytest.param("[]", id="array"),
        pytest.param('"applied_saved"', id="string"),
        pytest.param("12", id="number"),
        pytest.param("true", id="boolean"),
    ],
)
def test_check_rejects_non_object_jsonb(engine, raw: str) -> None:
    """CHECK 는 object 이기만 하면 통과시킨다 — 그 밖의 jsonb 갈래는 전부 거절한다."""
    with pytest.raises(IntegrityError):
        with engine.begin() as conn:
            seed_devices(conn, (HUB_MAC, "HUB"))
            conn.execute(
                text(
                    """
                    insert into hubs (id, name, mac_address, firmware_version, whitelist_report)
                    values (:id, :name, :mac, 'unknown', cast(:report as jsonb))
                    """
                ),
                {"id": str(HUB_ID), "name": HUB_MAC, "mac": HUB_MAC, "report": raw},
            )


def test_an_unknown_top_level_shape_inside_an_object_still_passes(engine) -> None:
    """모르는 phase·모르는 키가 섞인 object 도 통과한다 — 강한 스키마 검증은 도메인 몫이다.

    (정본 문서 §3 D3) 도메인은 이 값에서 필요한 필드만 느슨하게 복원하고, 이 CHECK 는
    "object 인가"만 잰다.
    """
    with engine.begin() as conn:
        _insert_hub(conn, whitelist_report={"phase": "busy_update", "unknown_field": 1})

    with engine.connect() as conn:
        stored = conn.execute(
            text("select whitelist_report from hubs where id = :id"),
            {"id": str(HUB_ID)},
        ).scalar_one()

    assert stored == {"phase": "busy_update", "unknown_field": 1}
