"""PostgresRuleControlRepository 통합 테스트 (ephemeral/compose Postgres).

TEST_DATABASE_URL 환경변수가 있으면 그 DB를, 없으면 로컬 compose Postgres를 쓴다.
둘 다 없으면 skip. Alembic head(20260711_0001 포함)가 적용되어 있어야 한다.

검증:
  ① rule_control_state upsert round-trip (1매장 1행, 2회 save → 최신본)
  ② 깨진 state jsonb → None 강하 (콜드스타트)
  ③ get_recent_observations — 노드별 최근 2개 최신순 + tz-aware + 노드 격리
  ④ get_active_store_policy — store-level ACTIVE 정책 로드 (parameters 포함)
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from uuid import UUID

import pytest
from sqlalchemy import create_engine, text

from app.core.adapters.outbound.postgres_rule_control_repository import (
    PostgresRuleControlRepository,
)
from app.core.domain.models.rule_control import (
    DesiredCommand,
    KitchenControlState,
    KitchenFsmPhase,
    StorePhase,
    StoreRuleControlState,
    ZoneControlState,
    ZoneFsmMode,
)

DB_URL = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"
)

STORE_ID = UUID("019702bb-0000-7000-8000-0000000000a1")
HUB_ID = UUID("019702bb-0000-7000-8000-0000000000b1")
AIRCON_1_ID = UUID("019702bb-0000-7000-8000-0000000000d1")
AIRCON_2_ID = UUID("019702bb-0000-7000-8000-0000000000d2")
NODE_1_ID = UUID("019702bb-0000-7000-8000-0000000000c1")
NODE_2_ID = UUID("019702bb-0000-7000-8000-0000000000c2")
POLICY_ID = UUID("019702bb-0000-7000-8000-0000000000e1")


def _make_engine():
    engine = create_engine(DB_URL)
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))
    except Exception:
        pytest.skip("test postgres unavailable")
    return engine


@pytest.fixture()
def engine():
    engine = _make_engine()
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("delete from rule_control_state where store_id = :s"), {"s": str(STORE_ID)}
        )
        conn.execute(
            text(
                "delete from sensor_readings where node_id in (:n1, :n2)"
            ),
            {"n1": str(NODE_1_ID), "n2": str(NODE_2_ID)},
        )
        conn.execute(text("delete from nodes where hub_id = :h"), {"h": str(HUB_ID)})
        conn.execute(text("delete from aircons where store_id = :s"), {"s": str(STORE_ID)})
        conn.execute(text("delete from hubs where id = :h"), {"h": str(HUB_ID)})
        conn.execute(
            text("delete from control_policies where store_id = :s"), {"s": str(STORE_ID)}
        )
        conn.execute(text("delete from stores where id = :s"), {"s": str(STORE_ID)})


def _seed(engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, 'RC통합 매장', '주소', '지역', 'RESTAURANT', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text(
                """
                insert into control_policies (
                    id, store_id, name, mode, status,
                    min_target_temp, max_target_temp, default_target_temp,
                    temperature_deadband_c, min_command_interval_seconds, parameters
                )
                values (
                    :id, :store_id, 'default', 'AUTO_CONTROL', 'ACTIVE',
                    22.0, 24.0, 23.0,
                    0.5, 300,
                    cast(:params as jsonb)
                )
                """
            ),
            {
                "id": str(POLICY_ID),
                "store_id": str(STORE_ID),
                "params": '{"rule_control": {"kitchen_sensor_node_id": "%s"}}' % NODE_2_ID,
            },
        )
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status, last_seen_at)
                values (:id, :store_id, 'RC 허브', :mac, '1.0.0', 'ONLINE', now())
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": f"RC:{str(HUB_ID)[-8:]}"},
        )
        for aircon_id, name in ((AIRCON_1_ID, "홀"), (AIRCON_2_ID, "주방")):
            conn.execute(
                text(
                    """
                    insert into aircons (id, store_id, name, brand, protocol, rated_kw, status)
                    values (:id, :store_id, :name, 'LG', 'LG2', 2.5, 'ACTIVE')
                    """
                ),
                {"id": str(aircon_id), "store_id": str(STORE_ID), "name": name},
            )
        for node_id, aircon_id, mac in (
            (NODE_1_ID, AIRCON_1_ID, f"RC:{str(NODE_1_ID)[-8:]}"),
            (NODE_2_ID, AIRCON_2_ID, f"RC:{str(NODE_2_ID)[-8:]}"),
        ):
            conn.execute(
                text(
                    """
                    insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                    values (:id, :aircon_id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                    """
                ),
                {
                    "id": str(node_id),
                    "aircon_id": str(aircon_id),
                    "hub_id": str(HUB_ID),
                    "mac": mac,
                },
            )


def _insert_reading(engine, node_id: UUID, temp: float, rh: float | None, measured_at: datetime):
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into sensor_readings (id, node_id, temperature, humidity, measured_at)
                values (gen_random_uuid(), :node_id, :temp, :rh, :measured_at)
                """
            ),
            {"node_id": str(node_id), "temp": temp, "rh": rh, "measured_at": measured_at},
        )


class TestStateRoundTrip:
    def test_load_missing_returns_none(self, engine):
        repo = PostgresRuleControlRepository(engine)
        assert repo.load(str(STORE_ID)) is None

    def test_upsert_round_trip_keeps_latest(self, engine):
        repo = PostgresRuleControlRepository(engine)
        first = StoreRuleControlState(
            phase=StorePhase.OPEN,
            zones={
                str(AIRCON_1_ID): ZoneControlState(
                    fsm=ZoneFsmMode.BOOST,
                    desired=DesiredCommand(power=True, mode="COOL", temp=22, fan="AUTO"),
                    last_publish_at=datetime(2026, 7, 11, 12, 0, tzinfo=timezone.utc),
                )
            },
            kitchen=KitchenControlState(
                phase=KitchenFsmPhase.VENTING,
                venting_until=datetime(2026, 7, 11, 13, 0, tzinfo=timezone.utc),
            ),
        )
        repo.save(str(STORE_ID), first)
        second = first.model_copy(update={"phase": StorePhase.PRE_CLOSE})
        repo.save(str(STORE_ID), second)

        loaded = repo.load(str(STORE_ID))
        assert loaded is not None
        assert loaded.phase is StorePhase.PRE_CLOSE
        zone = loaded.zones[str(AIRCON_1_ID)]
        assert zone.fsm is ZoneFsmMode.BOOST
        assert zone.desired == DesiredCommand(power=True, mode="COOL", temp=22, fan="AUTO")
        assert zone.last_publish_at is not None and zone.last_publish_at.tzinfo is not None
        assert loaded.kitchen.phase is KitchenFsmPhase.VENTING

        with engine.connect() as conn:
            count = conn.execute(
                text("select count(*) from rule_control_state where store_id = :s"),
                {"s": str(STORE_ID)},
            ).scalar()
        assert count == 1  # upsert — 행 불어나지 않음

    def test_corrupt_state_degrades_to_none(self, engine):
        with engine.begin() as conn:
            conn.execute(
                text(
                    """
                    insert into rule_control_state (store_id, schema_version, state)
                    values (:s, 1, cast(:state as jsonb))
                    """
                ),
                {"s": str(STORE_ID), "state": '{"zones": "이건 dict가 아님"}'},
            )
        repo = PostgresRuleControlRepository(engine)
        assert repo.load(str(STORE_ID)) is None


class TestRecentObservations:
    def test_returns_latest_two_per_node_desc(self, engine):
        base = datetime(2026, 7, 11, 12, 0, tzinfo=timezone.utc)
        for i, temp in enumerate([25.0, 26.0, 27.0]):  # 오래된 → 최신
            _insert_reading(engine, NODE_1_ID, temp, 55.0, base + timedelta(minutes=2 * i))
        _insert_reading(engine, NODE_2_ID, 30.0, None, base)

        repo = PostgresRuleControlRepository(engine)
        result = repo.get_recent_observations([str(NODE_1_ID), str(NODE_2_ID)], per_node=2)

        node1 = result[str(NODE_1_ID)]
        assert [o.temperature for o in node1] == [27.0, 26.0]  # 최신순, 3개 중 2개
        assert all(o.measured_at.tzinfo is not None for o in node1)
        assert node1[0].humidity == 55.0

        node2 = result[str(NODE_2_ID)]
        assert len(node2) == 1
        assert node2[0].humidity is None

    def test_empty_input_and_unknown_node(self, engine):
        repo = PostgresRuleControlRepository(engine)
        assert repo.get_recent_observations([]) == {}
        assert repo.get_recent_observations([str(UUID(int=42))]) == {}


class TestActivePolicy:
    def test_loads_store_level_policy_with_parameters(self, engine):
        repo = PostgresRuleControlRepository(engine)
        policy = repo.get_active_store_policy(str(STORE_ID))
        assert policy is not None
        assert float(policy.min_target_temp) == 22.0
        assert float(policy.default_target_temp) == 23.0
        assert float(policy.max_target_temp) == 24.0
        assert policy.parameters["rule_control"]["kitchen_sensor_node_id"] == str(NODE_2_ID)

    def test_missing_policy_returns_none(self, engine):
        with engine.begin() as conn:
            conn.execute(
                text("update control_policies set status = 'INACTIVE' where store_id = :s"),
                {"s": str(STORE_ID)},
            )
        repo = PostgresRuleControlRepository(engine)
        assert repo.get_active_store_policy(str(STORE_ID)) is None
