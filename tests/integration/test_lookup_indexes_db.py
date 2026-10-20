"""틱 · 수동 제어의 대상 조회와 ACK 매칭이 인덱스를 탈 수 있는지 — 실 DB 통합 테스트.

두 조회는 부를 때마다 테이블을 끝까지 훑었다.

- `get_manual_control_target` 은 에어컨에서 `nodes.aircon_id` 로 노드를 찾는다. 부분 유니크
  `uq_nodes_active_aircon_type` 은 status 조건이 붙어 있어 이 조인이 못 탄다
  → `ix_nodes_aircon_id`.
- `find_latest` 는 ACK 를 `(hub_id, payload ->> 'mqtt_cmd_id')` 로 찾는다
  → 표현식 인덱스 `ix_device_commands_hub_mqtt_cmd_id`.
- 허브 밑 노드 조회(`list_member_macs` 등)는 `nodes.hub_id` 로, 매장의 허브 목록은
  `hubs.store_id` 로 찾는다 → `ix_nodes_hub_id` · `ix_hubs_store_id`.

**어댑터가 실제로 내보내는 SQL 을 가로채 그대로 EXPLAIN 한다.** 손으로 적은 SQL 을 재면
어댑터가 다른 식을 내보내도 초록이 된다.

**플랜은 두 갈래로 잰다.** 드라이버는 같은 문장을 몇 번 돌린 뒤 준비 문장으로 바꾸고,
Postgres 는 준비 문장에 값이 빠진 제네릭 플랜을 쓸 수 있다. 그때 JSON 키가 바인드
파라미터(`payload ->> $2`)면 식이 인덱스(`payload ->> 'mqtt_cmd_id'`)와 달라, 인덱스는
앞 칸 `hub_id` 로만 타고 키 비교는 필터로 떨어진다 — 그 허브의 명령을 전부 읽는다.
값이 박힌 커스텀 플랜만 재면 이 차이가 안 보이고, 인덱스 이름만 재도 안 보인다.
그래서 인덱스 조건(`Index Cond`)에 그 식이 들어갔는지까지 본다.

테스트 DB 는 행이 거의 없어 플래너가 순차 스캔을 고른다. 그래서 EXPLAIN 하는 트랜잭션
안에서만 `enable_seqscan = off` 로 묻는다 — 「탈 수 있는가」를 재는 것이지 「지금 데이터에서
고르는가」를 재는 것이 아니다. 설정은 `SET LOCAL` 이라 롤백과 함께 사라진다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_device_command_queries import (
    PostgresDeviceCommandQueries,
)
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_hub_repository import PostgresHubRepository
from app.core.adapters.outbound.persistence.repositories.postgres_node_repository import (
    PostgresNodeRepository,
)
from tests.integration.conftest import DB_URL, make_integration_engine

# 조회만 한다 — 행을 심지 않는다. 없는 id 로 불러도 SQL 은 똑같이 나간다.
STORE_ID = UUID("019701ce-0000-7000-8000-000003190a01")
AIRCON_ID = UUID("019701ce-0000-7000-8000-000003190c01")
HUB_MAC = "31:90:00:00:0D:01"
HUB_ID = UUID("019701ce-0000-7000-8000-000003190d01")

_PLAN_MODES = ("force_custom_plan", "force_generic_plan")
_PYFORMAT = re.compile(r"%\((\w+)\)s")


@pytest.fixture()
def engine() -> Iterator[Engine]:
    engine = make_integration_engine(DB_URL, required_tables={"nodes": "", "hubs": "", "device_commands": ""})
    yield engine
    engine.dispose()


def _emitted_select(engine: Engine, call: Callable[[sessionmaker], Any]) -> tuple[str, dict]:
    """`call` 이 내보낸 SELECT 한 문장과 그 파라미터."""
    captured: list[tuple[str, dict]] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().lower().startswith("select"):
            captured.append((statement, dict(parameters or {})))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        call(sessionmaker(engine))
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(captured) == 1, f"SELECT 가 한 문장이 아니다: {len(captured)}"
    return captured[0]


def _sql_literal(value: Any) -> str:
    if isinstance(value, bool) or value is None:
        raise AssertionError(f"이 테스트가 다룰 값이 아니다: {value!r}")
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _index_conds(node: dict) -> dict[str, str]:
    conds = {node["Index Name"]: node.get("Index Cond", "")} if "Index Name" in node else {}
    for child in node.get("Plans", []):
        conds |= _index_conds(child)
    return conds


def _plan_indexes(engine: Engine, statement: str, parameters: dict, plan_mode: str) -> dict[str, str]:
    """준비 문장으로 세운 뒤 `plan_mode` 플랜을 EXPLAIN 해 그 플랜이 쓰는 인덱스 → 인덱스 조건.

    pyformat 자리표시자(`%(name)s`)를 `$n` 으로 바꿔 PREPARE 하고, 값은 EXECUTE 에 넘긴다 —
    운영에서 드라이버가 준비 문장을 쓸 때와 같은 모양이다.
    """
    order: list[str] = []

    def to_positional(match: re.Match[str]) -> str:
        name = match.group(1)
        if name not in order:
            order.append(name)
        return f"${order.index(name) + 1}"

    prepared = _PYFORMAT.sub(to_positional, statement)
    arguments = ", ".join(_sql_literal(parameters[name]) for name in order)
    execute = f"EXECUTE lookup_index_probe({arguments})" if order else "EXECUTE lookup_index_probe"
    with engine.connect() as conn:
        # 준비 문장은 트랜잭션이 아니라 세션에 남는다 — 롤백으로는 안 지워져서 풀에 돌아간
        # 커넥션의 다음 PREPARE 가 「이미 있다」로 깨진다. 트랜잭션이 끝난 뒤 따로 지운다.
        try:
            with conn.begin():
                conn.execute(text("SET LOCAL enable_seqscan = off"))
                conn.execute(text(f"SET LOCAL plan_cache_mode = {plan_mode}"))
                conn.exec_driver_sql(f"PREPARE lookup_index_probe AS {prepared}".replace("%", "%%"))
                plan = conn.exec_driver_sql(f"EXPLAIN (FORMAT JSON) {execute}").scalar_one()
                conn.rollback()
        finally:
            conn.exec_driver_sql("DEALLOCATE ALL")
            conn.commit()
    if isinstance(plan, str):
        plan = json.loads(plan)
    return _index_conds(plan[0]["Plan"])


@pytest.mark.parametrize("plan_mode", _PLAN_MODES)
def test_manual_control_target_finds_nodes_by_aircon_index(engine, plan_mode):
    """에어컨 → IR 노드 조인이 `ix_nodes_aircon_id` 를 탄다."""
    statement, parameters = _emitted_select(
        engine,
        lambda factory: PostgresDeviceCommandQueries(factory).get_manual_control_target(
            str(STORE_ID), str(AIRCON_ID)
        ),
    )

    indexes = _plan_indexes(engine, statement, parameters, plan_mode)

    assert "aircon_id" in indexes.get("ix_nodes_aircon_id", ""), indexes


@pytest.mark.parametrize("plan_mode", _PLAN_MODES)
def test_manual_control_targets_find_nodes_by_aircon_index(engine, plan_mode):
    """틱의 묶음판도 에어컨 → IR 노드 조인이 `ix_nodes_aircon_id` 를 탄다."""
    statement, parameters = _emitted_select(
        engine,
        lambda factory: PostgresDeviceCommandQueries(factory).get_manual_control_targets(
            [str(STORE_ID)], [str(AIRCON_ID)]
        ),
    )

    indexes = _plan_indexes(engine, statement, parameters, plan_mode)

    assert "aircon_id" in indexes.get("ix_nodes_aircon_id", ""), indexes


@pytest.mark.parametrize("plan_mode", _PLAN_MODES)
def test_find_latest_matches_ack_by_hub_and_mqtt_cmd_id_index(engine, plan_mode):
    """ACK 매칭이 `(hub_id, payload ->> 'mqtt_cmd_id')` 표현식 인덱스를 두 칸 다 탄다 — 제네릭 플랜에서도.

    `hub_id` 만 조건이고 키 비교가 필터면 그 허브의 명령 이력을 전부 읽는다 — 두 칸이 다
    인덱스 조건에 있어야 한 행으로 바로 간다.
    """
    statement, parameters = _emitted_select(
        engine,
        lambda factory: PostgresDeviceCommandRepository(factory).find_latest(hub_mac=HUB_MAC, mqtt_cmd_id=77),
    )

    indexes = _plan_indexes(engine, statement, parameters, plan_mode)

    cond = indexes.get("ix_device_commands_hub_mqtt_cmd_id", "")
    assert "hub_id" in cond and "'mqtt_cmd_id'" in cond, indexes


@pytest.mark.parametrize("plan_mode", _PLAN_MODES)
def test_member_macs_find_nodes_by_hub_index(engine, plan_mode):
    """허브 밑 노드 조회가 `ix_nodes_hub_id` 를 탄다."""
    statement, parameters = _emitted_select(
        engine, lambda factory: PostgresNodeRepository(factory).list_member_macs(HUB_ID)
    )

    indexes = _plan_indexes(engine, statement, parameters, plan_mode)

    assert "hub_id" in indexes.get("ix_nodes_hub_id", ""), indexes


@pytest.mark.parametrize("plan_mode", _PLAN_MODES)
def test_store_hubs_find_by_store_index_and_count_nodes_by_hub_index(engine, plan_mode):
    """매장의 허브 목록이 `ix_hubs_store_id` 로 허브를 찾고, 허브마다 노드 수를 `ix_nodes_hub_id` 로 센다."""
    statement, parameters = _emitted_select(
        engine, lambda factory: PostgresHubRepository(factory).find_all(store_id=STORE_ID)
    )

    indexes = _plan_indexes(engine, statement, parameters, plan_mode)

    assert "store_id" in indexes.get("ix_hubs_store_id", ""), indexes
    assert "hub_id" in indexes.get("ix_nodes_hub_id", ""), indexes
