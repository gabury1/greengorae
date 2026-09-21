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

import importlib.util
import json
from pathlib import Path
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


def _migration_module():
    """`20260921_0003` 모듈을 경로로 불러온다 — 숫자로 시작해 `import` 문으로는 못 부른다.

    (`test_zone_schedule_day_start_migration_db.py` 와 같은 기법) 칼럼·제약 이름을 여기
    베껴 적지 않는 이유는, 베끼면 마이그레이션이 이름을 바꿔도 이 테스트가 옛 이름을
    쥔 채 계속 초록이기 때문이다 — 상수를 직접 읽어야 이름이 갈리는 순간 이 테스트도
    같이 깨진다.
    """
    path = Path(__file__).resolve().parents[2] / "migrations" / "versions"
    path = path / "20260921_0003_add_hub_whitelist_report.py"
    spec = importlib.util.spec_from_file_location("migration_20260921_0003", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _hub_columns(conn) -> set[str]:
    return {
        row.column_name
        for row in conn.execute(
            text(
                """
                select column_name from information_schema.columns
                where table_schema = 'public' and table_name = 'hubs'
                """
            )
        )
    }


def test_up_down_up_round_trip_does_not_lose_the_columns(engine) -> None:
    """마이그레이션의 downgrade → upgrade DDL 을 실제로 왕복시킨다(검수 지적 #9).

    `alembic downgrade -1` / `upgrade head` 를 CLI 로 직접 돌리는 것은 이 파일이 공유하는
    로컬 통합 DB 의 스키마를 **전역으로** 바꾼다 — 같은 순간 다른 프로세스가 돌리는 형제
    통합 테스트가 "칼럼이 없다"로 거짓 실패한다(`tests/integration/conftest.py` 의 DB_URL
    주석 — 병렬의 실제 경계가 이 DB 다). 그래서 여기서는 **트랜잭션 하나 안에서** 마이그레이션
    모듈의 DDL 을 그대로 재생하고 끝에 롤백한다 — Postgres 의 DDL 은 트랜잭션에 걸리므로
    커밋 전까지는 다른 세션에서 안 보이고, 롤백하면 흔적 없이 사라진다.
    """
    module = _migration_module()

    with engine.connect() as conn:
        transaction = conn.begin()
        try:
            before = _hub_columns(conn)
            assert module._REPORT_COLUMN in before
            assert module._OBSERVED_AT_COLUMN in before

            # downgrade 순서 그대로: CHECK 드롭 → 칼럼 둘 드롭.
            conn.execute(text(f"ALTER TABLE {module._TABLE} DROP CONSTRAINT {module._SHAPE_CONSTRAINT}"))
            conn.execute(text(f"ALTER TABLE {module._TABLE} DROP COLUMN {module._OBSERVED_AT_COLUMN}"))
            conn.execute(text(f"ALTER TABLE {module._TABLE} DROP COLUMN {module._REPORT_COLUMN}"))

            after_down = _hub_columns(conn)
            assert module._REPORT_COLUMN not in after_down
            assert module._OBSERVED_AT_COLUMN not in after_down

            # upgrade 순서 그대로: 칼럼 둘 추가 → CHECK 재생성.
            conn.execute(text(f"ALTER TABLE {module._TABLE} ADD COLUMN {module._REPORT_COLUMN} jsonb"))
            conn.execute(
                text(f"ALTER TABLE {module._TABLE} ADD COLUMN {module._OBSERVED_AT_COLUMN} timestamptz")
            )
            conn.execute(
                text(
                    f"ALTER TABLE {module._TABLE} ADD CONSTRAINT {module._SHAPE_CONSTRAINT} "
                    f"CHECK ({module._REPORT_COLUMN} IS NULL OR "
                    f"jsonb_typeof({module._REPORT_COLUMN}) = 'object')"
                )
            )

            after_up = _hub_columns(conn)
            assert after_up == before
        finally:
            transaction.rollback()

    # 롤백 뒤 — 다른 트랜잭션(=다른 커넥션)에서도 원래 스키마 그대로다.
    with engine.connect() as conn:
        assert _hub_columns(conn) == before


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
