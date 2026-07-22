"""mobile temperature-range 실 DB 통합 테스트.

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
Alembic head까지 마이그레이션이 적용되어 있어야 한다.

검증 시나리오:
  ① default가 새 범위 안 -> 유지, CHECK 통과
  ② default가 새 min보다 낮음 -> 새 min으로 클램프
  ③ default가 새 max보다 높음 -> 새 max로 클램프
  ④ get_store_settings -> 활성 정책의 temperature_range 반환
  ⑤ 정책 없는 store -> temperature_range None + business_hours (P2 폴백)
  ⑥ 정책 없는 store update -> None
"""

from __future__ import annotations

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.postgres_store_repository import PostgresStoreRepository

from tests.integration.conftest import make_integration_engine


DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

STORE_ID = "019700ff-0000-7000-8000-0000000000f1"
POLICY_ID = "019700ff-0000-7000-8000-0000000000f2"
STORE_NO_POLICY_ID = "019700ff-0000-7000-8000-0000000000f3"

_ALL_STORE_IDS = (STORE_ID, STORE_NO_POLICY_ID)


def _make_engine():
    return make_integration_engine(DB_URL)


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from control_policies where store_id = any(:ids)"),
            {"ids": list(_ALL_STORE_IDS)},
        )
        conn.execute(
            text("delete from stores where id = any(:ids)"),
            {"ids": list(_ALL_STORE_IDS)},
        )


def _seed_store(
    conn,
    store_id: str,
    business_hours_json: str = "{}",
    status: str = "ACTIVE",
) -> None:
    conn.execute(
        text(
            """
            insert into stores (id, name, address, region, store_type, status, business_hours)
            values (:id, 'TEMP TEST', 'addr', 'seoul', 'pc_cafe', :status, cast(:bh as jsonb))
            """
        ),
        {"id": store_id, "bh": business_hours_json, "status": status},
    )


def _seed_policy(
    conn,
    store_id: str,
    min_c: float,
    max_c: float,
    default_c: float,
) -> None:
    conn.execute(
        text(
            """
            insert into control_policies (
                id, store_id, name, mode, status,
                min_target_temp, max_target_temp, default_target_temp,
                temperature_deadband_c, min_command_interval_seconds
            )
            values (
                :id, :store_id, 'default', 'AUTO_CONTROL', 'ACTIVE',
                :min_c, :max_c, :default_c,
                0.5, 300
            )
            """
        ),
        {
            "id": POLICY_ID,
            "store_id": store_id,
            "min_c": min_c,
            "max_c": max_c,
            "default_c": default_c,
        },
    )


def _stored_default(engine, store_id: str) -> float:
    with engine.connect() as conn:
        row = (
            conn.execute(
                text(
                    "select default_target_temp from control_policies "
                    "where store_id = :sid and aircon_id is null and status = 'ACTIVE'"
                ),
                {"sid": store_id},
            )
            .mappings()
            .first()
        )
    return float(row["default_target_temp"])


@pytest.fixture()
def repo():
    engine = _make_engine()
    _cleanup(engine)
    yield PostgresStoreRepository(sessionmaker(engine))
    _cleanup(engine)


def _seed(min_c, max_c, default_c, store_id=STORE_ID):
    engine = create_engine(DB_URL)
    with engine.begin() as conn:
        _seed_store(conn, store_id, '{"weekly": {}, "overrides": []}')
        _seed_policy(conn, store_id, min_c, max_c, default_c)
    return engine


def test_update_keeps_default_inside_new_range(repo):
    engine = _seed(min_c=22.0, max_c=28.0, default_c=25.0)

    result = repo.update_store_temperature_range(STORE_ID, 24.0, 27.0)

    assert result is not None
    assert result.min_c == 24.0
    assert result.max_c == 27.0
    # 25 is inside [24, 27] -> unchanged, CHECK(min<=default<=max) holds.
    assert _stored_default(engine, STORE_ID) == 25.0


def test_update_clamps_default_up_to_new_min(repo):
    engine = _seed(min_c=20.0, max_c=28.0, default_c=21.0)

    repo.update_store_temperature_range(STORE_ID, 24.0, 27.0)

    # old default 21 < new min 24 -> clamps up to 24.
    assert _stored_default(engine, STORE_ID) == 24.0


def test_update_clamps_default_down_to_new_max(repo):
    engine = _seed(min_c=20.0, max_c=29.0, default_c=29.0)

    repo.update_store_temperature_range(STORE_ID, 24.0, 27.0)

    # old default 29 > new max 27 -> clamps down to 27.
    assert _stored_default(engine, STORE_ID) == 27.0


def test_get_store_settings_returns_active_policy_range(repo):
    _seed(min_c=24.0, max_c=27.0, default_c=25.0)

    settings = repo.get_store_settings(STORE_ID)

    assert settings is not None
    assert settings.temperature_range is not None
    assert settings.temperature_range.min_c == 24.0
    assert settings.temperature_range.max_c == 27.0


def test_get_store_settings_falls_back_when_store_has_no_policy(repo):
    engine = create_engine(DB_URL)
    with engine.begin() as conn:
        _seed_store(conn, STORE_NO_POLICY_ID, '{"weekly": {}, "overrides": []}')

    settings = repo.get_store_settings(STORE_NO_POLICY_ID)

    assert settings is not None
    assert settings.temperature_range is None
    assert settings.business_hours == {"weekly": {}, "overrides": []}


def test_update_without_active_policy_returns_none(repo):
    engine = create_engine(DB_URL)
    with engine.begin() as conn:
        _seed_store(conn, STORE_NO_POLICY_ID)

    assert repo.update_store_temperature_range(STORE_NO_POLICY_ID, 24.0, 27.0) is None

    with engine.connect() as conn:
        count = conn.execute(
            text(
                """
                select count(*)
                from control_policies
                where store_id = :sid
                  and aircon_id is null
                  and status = 'ACTIVE'
                """
            ),
            {"sid": STORE_NO_POLICY_ID},
        ).scalar_one()

    assert count == 0


def test_update_business_hours_does_not_filter_by_store_status(repo):
    engine = create_engine(DB_URL)
    business_hours = {
        "weekly": {
            "mon": {"open": "09:00", "close": "22:00"},
            "tue": {"open": "09:00", "close": "22:00"},
            "wed": {"open": "09:00", "close": "22:00"},
            "thu": {"open": "09:00", "close": "22:00"},
            "fri": {"open": "09:00", "close": "23:00"},
            "sat": {"open": "00:00", "close": "24:00"},
            "sun": None,
        },
        "overrides": [],
    }
    with engine.begin() as conn:
        _seed_store(conn, STORE_NO_POLICY_ID, "{}", status="ARCHIVED")

    result = repo.update_store_business_hours(STORE_NO_POLICY_ID, business_hours)

    assert result == business_hours
    # RETURNING 값만 보면 커밋 누락을 못 잡는다 — 별도 연결로 되읽어 반영을 확인한다.
    with engine.connect() as conn:
        stored = conn.execute(
            text("select business_hours from stores where id = :sid"),
            {"sid": STORE_NO_POLICY_ID},
        ).scalar_one()
    assert stored == business_hours
