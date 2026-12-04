"""화면 조회가 쌓이는 테이블을 인덱스 조건으로 좁혀 읽는지 — 실 DB 통합 테스트.

최신 센서값을 찾는 조회는 매장 조건이 조인 두 단계 너머(`hubs.store_id`)에 걸려 있어
플래너가 매장에서 출발하지 못했다. `sensor_readings` 를 PK `(measured_at, id)` 역방향으로
훑으며 그 매장 행이 나올 때까지 내려가고, 센서값이 없는 매장이면 테이블 끝까지 읽는다.
매장의 센서 노드를 먼저 고르고 노드마다 `ix_sensor_readings_node_measured_at` 으로 최신
한 건을 찾으면 읽는 양이 노드 수에 묶인다.

최근 명령을 찾는 조회는 `device_commands` 에 `store_id` 가 없어 매장 조건이 서로 다른 조인
테이블에 걸친 OR(에어컨 경로 / 노드 → 에어컨 경로 / 허브 경로)였다. 플래너가 매장에서
출발하지 못해 명령 이력을 전부 읽는다. 「매장 → 에어컨 → 명령」으로 쓰면
`ix_device_commands_aircon_created_at` 으로 그 매장 에어컨들의 명령만 읽는다.

**「Seq Scan 이 없다」만으로는 모자란다.** 순차 스캔을 끄면 플래너는 PK 인덱스를 조건 없이
처음부터 끝까지 읽는 길을 고른다 — 이름은 인덱스 스캔이지만 테이블 전수와 같다. 그래서
그 테이블을 읽는 모든 자리가 정해진 인덱스를 **인덱스 조건(`Index Cond`)으로** 타는지 본다.

**어댑터가 실제로 내보내는 SQL 을 가로채 그대로 EXPLAIN 한다.** 손으로 적은 SQL 을 재면
어댑터가 다른 문장을 내보내도 초록이 된다. 커스텀 · 제네릭 두 플랜을 다 잰다 — 드라이버가
준비 문장으로 바꾼 뒤에는 값이 빠진 제네릭 플랜이 쓰일 수 있다.

**빈 테이블에서 재면 아무 플랜이나 싸다.** 통계가 없으면 PK 역방향 스캔과 노드 인덱스
스캔의 비용이 같게 나와 플래너가 정렬이 필요 없는 PK 쪽을 고른다 — 운영 규모에서 고르는
길과 다르다. 그래서 트랜잭션 하나를 열어 센서값 · 명령 이력을 심고 ANALYZE 한 뒤 그 안에서
묻고, 모듈이 끝나면 롤백한다. 예전 모양이 PK 역방향을 고르는 것은 노드 수보다 노드당 이력이
깊을 때라 매장은 적게, 이력은 깊게 심는다. 재는 매장은 센서 노드 · 에어컨은 있는데 센서값 ·
명령이 한 건도 없는 매장이다 — 예전 모양에서 테이블 끝까지 읽던 가장 나쁜 경우다.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import event, text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_control_aircon_queries import (
    PostgresControlAirconQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_feedback_queries import PostgresFeedbackQueries
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from tests.integration.conftest import DB_URL, make_integration_engine

# 매장 한 줄만 심는다 — 매장이 없으면 상세 조회가 첫 문장에서 돌아가 센서값 문장을 안 낸다.
STORE_ID = UUID("019701ce-0000-7000-8000-0000033a0a01")

_PLAN_MODES = ("force_custom_plan", "force_generic_plan")

# 운영 규모의 모양을 작게 흉내 낸다. 다른 매장 500곳이 에어컨을 하나씩 갖고 명령은 그 500대에
# 얕게 퍼진다(에어컨당 80건). 센서는 그중 20곳에만 허브 · 센서 노드를 두고 깊게 심는다(노드당
# 2천 건). 두 테이블에서 예전 모양이 끝까지 읽는 조건이 반대라서다 — 센서값은 노드당 이력이
# 노드 수보다 깊을 때 PK 역방향을 고르고, 명령은 매장 몫이 테이블의 작은 조각일 때라야 인덱스가
# 순차 스캔보다 싸다. 재는 매장(STORE_ID)도 허브 · 에어컨 · 센서 노드를 갖지만 이력은 없다.
# MAC 은 다른 테스트의 잔재와 안 겹치게 접두사를 따로 쓴다.
_OTHER_STORES = 500
_SENSOR_STORES = 20
_HISTORY_ROWS = 40_000
_SEED_VOLUME = (
    """
    insert into stores (id, name, address, region, store_type, status)
    select ('019701ce-0000-7000-8a00-' || lpad(to_hex(g), 12, '0'))::uuid, '플랜 이웃 ' || g,
           '주소', '지역', 'CAFE', 'ACTIVE'
    from generate_series(1, :others) g
    """,
    """
    insert into aircons (id, store_id, name, brand, protocol, status)
    select ('019701ce-0000-7000-8a02-' || lpad(to_hex(g), 12, '0'))::uuid,
           case when g = 0 then cast(:store_id as uuid)
                else ('019701ce-0000-7000-8a00-' || lpad(to_hex(g), 12, '0'))::uuid end,
           '에어컨', 'LG', 'IR', 'ACTIVE'
    from generate_series(0, :others) g
    """,
    """
    insert into devices (mac_address, device_type)
    select 'PLAN:H:' || g, 'HUB' from generate_series(0, :sensor_stores) g
    union all
    select 'PLAN:N:' || g, 'SENSOR_NODE' from generate_series(0, :sensor_stores) g
    """,
    """
    insert into hubs (id, store_id, name, mac_address, firmware_version, status)
    select ('019701ce-0000-7000-8a01-' || lpad(to_hex(g), 12, '0'))::uuid,
           case when g = 0 then cast(:store_id as uuid)
                else ('019701ce-0000-7000-8a00-' || lpad(to_hex(g), 12, '0'))::uuid end,
           '허브', 'PLAN:H:' || g, '1.0.0', 'ONLINE'
    from generate_series(0, :sensor_stores) g
    """,
    """
    insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
    select ('019701ce-0000-7000-8a03-' || lpad(to_hex(g), 12, '0'))::uuid,
           ('019701ce-0000-7000-8a02-' || lpad(to_hex(g), 12, '0'))::uuid,
           ('019701ce-0000-7000-8a01-' || lpad(to_hex(g), 12, '0'))::uuid,
           'PLAN:N:' || g, 'SENSOR_NODE', '1.0.0', 'ONLINE'
    from generate_series(0, :sensor_stores) g
    """,
    """
    insert into sensor_readings (id, node_id, temperature, measured_at)
    select gen_random_uuid(),
           ('019701ce-0000-7000-8a03-' || lpad(to_hex(1 + g % :sensor_stores), 12, '0'))::uuid,
           25.0, now() - make_interval(secs => g)
    from generate_series(1, :history) g
    """,
    """
    insert into device_commands (
        id, aircon_id, command_type, payload, source, status, sent_at, acked_at, created_at
    )
    select gen_random_uuid(),
           ('019701ce-0000-7000-8a02-' || lpad(to_hex(1 + g % :others), 12, '0'))::uuid,
           'IR_SEND', '{}'::jsonb, 'AUTO', 'ACKED',
           now() - make_interval(secs => g), now() - make_interval(secs => g),
           now() - make_interval(secs => g)
    from generate_series(1, :history) g
    """,
    "analyze stores, hubs, aircons, nodes, sensor_readings, device_commands",
)
_PYFORMAT = re.compile(r"%\((\w+)\)s")

_SENSOR_READINGS = ("sensor_readings", "ix_sensor_readings_node_measured_at", "node_id")

_SENSOR_QUERIES: dict[str, Callable[[sessionmaker], Any]] = {
    "list_store_summaries": lambda factory: PostgresStoreQueries(factory).list_store_summaries(),
    "get_store_detail": lambda factory: PostgresStoreQueries(factory).get_store_detail(str(STORE_ID)),
    "get_store_status_snapshot": lambda factory: PostgresStoreQueries(factory).get_store_status_snapshot(
        str(STORE_ID)
    ),
    "list_store_aircon_snapshots": lambda factory: PostgresStoreQueries(factory).list_store_aircon_snapshots(
        str(STORE_ID)
    ),
    "list_store_aircon_snapshots_for_stores": lambda factory: PostgresStoreQueries(
        factory
    ).list_store_aircon_snapshots_for_stores([str(STORE_ID)]),
    "get_store_aircon_temperatures": lambda factory: PostgresControlAirconQueries(
        factory
    ).get_store_aircon_temperatures(str(STORE_ID)),
}


_DEVICE_COMMANDS = ("device_commands", "ix_device_commands_aircon_created_at", "aircon_id")

_COMMAND_QUERIES: dict[str, Callable[[sessionmaker], Any]] = {
    "get_store_status_snapshot": lambda factory: PostgresStoreQueries(factory).get_store_status_snapshot(
        str(STORE_ID)
    ),
    "list_recent_event_sources": lambda factory: PostgresFeedbackQueries(factory).list_recent_event_sources(
        store_id=str(STORE_ID),
        command_statuses=("ACKED",),
        command_types=("IR_SEND",),
        feedback_types=("STEP_DOWN",),
        limit=20,
        after=None,
    ),
    "find_all": lambda factory: PostgresDeviceCommandRepository(factory).find_all(store_id=str(STORE_ID)),
}


def _cleanup(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


@pytest.fixture(scope="module")
def engine() -> Iterator[Engine]:
    engine = make_integration_engine(
        DB_URL, required_tables={"stores": "", "sensor_readings": "", "device_commands": ""}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '플랜 검사 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
    yield engine
    _cleanup(engine)
    engine.dispose()


@pytest.fixture(scope="module")
def seeded(engine: Engine) -> Iterator[Connection]:
    """이력을 심고 ANALYZE 한 채 열어 둔 트랜잭션 — 모듈이 끝나면 롤백한다.

    어댑터의 세션은 이 트랜잭션을 못 본다. 문장을 가로채는 데는 커밋된 매장 한 줄이면
    충분하고, 이력은 플랜을 묻는 여기서만 있으면 된다.
    """
    conn = engine.connect()
    tx = conn.begin()
    try:
        for seed in _SEED_VOLUME:
            conn.execute(
                text(seed),
                {
                    "store_id": str(STORE_ID),
                    "others": _OTHER_STORES,
                    "sensor_stores": _SENSOR_STORES,
                    "history": _HISTORY_ROWS,
                },
            )
        yield conn
    finally:
        tx.rollback()
        conn.close()


def _emitted_selects(engine: Engine, call: Callable[[sessionmaker], Any]) -> list[tuple[str, dict]]:
    """`call` 이 내보낸 SELECT 문장과 그 파라미터 전부."""
    captured: list[tuple[str, dict]] = []

    def capture(conn, cursor, statement, parameters, context, executemany):
        if statement.lstrip().lower().startswith("select"):
            captured.append((statement, dict(parameters or {})))

    event.listen(engine, "before_cursor_execute", capture)
    try:
        call(sessionmaker(engine))
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    return captured


def _sql_literal(value: Any) -> str:
    if value is None:
        # 최근 이벤트의 UNION 이 피드백 쪽 빈 칸을 `CAST(NULL AS TEXT)` 바인드로 채운다.
        return "NULL"
    if isinstance(value, bool):
        raise AssertionError(f"이 테스트가 다룰 값이 아니다: {value!r}")
    if isinstance(value, int):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _explain(conn: Connection, statement: str, parameters: dict, plan_mode: str) -> dict:
    """이력을 심은 트랜잭션에서 준비 문장으로 세운 뒤 `plan_mode` 플랜의 JSON 루트.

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
    execute = f"EXECUTE screen_plan_probe({arguments})" if order else "EXECUTE screen_plan_probe"
    conn.execute(text(f"SET LOCAL plan_cache_mode = {plan_mode}"))
    conn.exec_driver_sql(f"PREPARE screen_plan_probe AS {prepared}".replace("%", "%%"))
    # 준비 문장은 트랜잭션이 아니라 세션에 남는다 — 다음 PREPARE 가 「이미 있다」로 깨지지
    # 않게 바로 지운다.
    try:
        plan = conn.exec_driver_sql(f"EXPLAIN (FORMAT JSON) {execute}").scalar_one()
    finally:
        conn.exec_driver_sql("DEALLOCATE screen_plan_probe")
    if isinstance(plan, str):
        plan = json.loads(plan)
    return plan[0]["Plan"]


def _walk(node: dict, ancestors: tuple[dict, ...] = ()) -> Iterator[tuple[dict, tuple[dict, ...]]]:
    """플랜 노드와 그 조상(가까운 것부터)."""
    yield node, ancestors
    for child in node.get("Plans", []):
        yield from _walk(child, (node, *ancestors))


# hypertable 의 청크 이름. TimescaleDB 는 hypertable 을 읽을 때 `Custom Scan (ChunkAppend)` 아래에
# 청크마다 스캔을 단다 — 그 스캔의 `Relation Name` 은 표 이름이 아니라 청크 이름이다.
_CHUNK_NAME = re.compile(r"^_hyper_\d+_\d+_chunk$")
# 자식 스캔들을 이어 붙일 뿐 행을 직접 읽지 않는 노드. 청크 스캔 위의 이 노드들은 `Limit` 을 찾을
# 때 건너뛴다(정렬된 ChunkAppend 는 첫 청크에서 한 건을 채우면 나머지 청크를 실행하지 않는다).
_APPEND_NODES = ("Append", "Merge Append")
_APPEND_PROVIDERS = ("ChunkAppend", "ConstraintAwareAppend")


def _is_append(node: dict) -> bool:
    return node["Node Type"] in _APPEND_NODES or node.get("Custom Plan Provider") in _APPEND_PROVIDERS


def _scans_of(plan: dict, table: str) -> list[tuple[dict, tuple[dict, ...]]]:
    """`table` 을 실제로 읽는 스캔 노드. hypertable 이면 `ChunkAppend` 가 아니라 그 아래 청크 스캔이다."""
    return [
        (node, ancestors)
        for node, ancestors in _walk(plan)
        if not _is_append(node)
        and (
            node.get("Relation Name") == table
            or (
                _CHUNK_NAME.match(node.get("Relation Name", ""))
                and any(a.get("Relation Name") == table for a in ancestors if _is_append(a))
            )
        )
    ]


def _capped_by_limit(ancestors: tuple[dict, ...]) -> bool:
    """스캔 바로 위가 (정렬을 거쳐) `Limit` 인가 — 노드마다 앞의 한두 건만 읽고 멈춘다.

    인덱스 조건으로 노드를 좁혀도 그 노드의 이력을 전부 읽어 바깥에서 고르면 읽는 양이
    이력 길이를 따라 는다.
    """
    for ancestor in ancestors:
        # `Result` 는 컬럼만 다시 고르는 노드다. hypertable 은 ChunkAppend 위에 이것을 얹는다.
        if _is_append(ancestor) or ancestor["Node Type"] == "Result":
            continue
        if ancestor["Node Type"] == "Limit":
            return True
        if ancestor["Node Type"] not in ("Sort", "Incremental Sort"):
            return False
    return False


def _is_index(actual: str | None, index: str) -> bool:
    """청크의 인덱스는 `_hyper_<n>_<m>_chunk_` 를 앞에 붙인 이름이다."""
    return actual == index or (actual or "").endswith(f"_chunk_{index}")


def _narrowed_by(scan: dict, index: str, column: str) -> bool:
    """이 스캔이 `index` 를 `column` 조건으로 타는가. 비트맵이면 아래 인덱스 스캔을 본다."""
    if scan["Node Type"] in ("Index Scan", "Index Only Scan"):
        return _is_index(scan.get("Index Name"), index) and column in scan.get("Index Cond", "")
    if scan["Node Type"] == "Bitmap Heap Scan":
        return any(
            _is_index(child.get("Index Name"), index) and column in child.get("Index Cond", "")
            for child, _ in _walk(scan)
            if child["Node Type"] == "Bitmap Index Scan"
        )
    return False


def _scans_in(engine: Engine, seeded: Connection, call, plan_mode: str, table: str):
    scans: list[tuple[dict, tuple[dict, ...]]] = []
    for statement, parameters in _emitted_selects(engine, call):
        if table in statement:
            scans += _scans_of(_explain(seeded, statement, parameters, plan_mode), table)
    assert scans, f"{table} 를 읽는 스캔이 플랜에 없다"
    return scans


def _describe(scan: dict) -> str:
    return f"{scan['Node Type']} {scan.get('Index Name', '')} cond={scan.get('Index Cond', '')!r}"


@pytest.mark.parametrize("plan_mode", _PLAN_MODES)
@pytest.mark.parametrize("query", sorted(_SENSOR_QUERIES))
def test_latest_sensor_reads_one_row_per_node_by_node_index(engine, seeded, query, plan_mode):
    """최신 센서값 조회 다섯이 `sensor_readings` 를 노드마다 노드 인덱스로 한 건씩만 읽는다."""
    table, index, column = _SENSOR_READINGS
    scans = _scans_in(engine, seeded, _SENSOR_QUERIES[query], plan_mode, table)

    wide = [_describe(scan) for scan, _ in scans if not _narrowed_by(scan, index, column)]
    assert not wide, f"{table} 를 {index}({column}) 조건 없이 읽는다: {wide}"
    uncapped = [_describe(scan) for scan, ancestors in scans if not _capped_by_limit(ancestors)]
    assert not uncapped, f"{table} 를 노드마다 끝까지 읽는다(바로 위에 Limit 이 없다): {uncapped}"


@pytest.mark.parametrize("plan_mode", _PLAN_MODES)
@pytest.mark.parametrize("query", sorted(_COMMAND_QUERIES))
def test_store_commands_read_by_aircon_index(engine, seeded, query, plan_mode):
    """명령 조회 셋이 `device_commands` 를 매장 에어컨의 `aircon_id` 인덱스 조건으로만 읽는다.

    정렬까지 인덱스로 하라는 것은 아니다 — 앱 홈 · 최근 이벤트는 `coalesce(acked_at, created_at)`
    로 정렬해 인덱스 순서와 다르다. 읽는 양이 그 매장 에어컨들의 명령으로 묶이면 된다.
    """
    table, index, column = _DEVICE_COMMANDS
    scans = _scans_in(engine, seeded, _COMMAND_QUERIES[query], plan_mode, table)

    wide = [_describe(scan) for scan, _ in scans if not _narrowed_by(scan, index, column)]
    assert not wide, f"{table} 를 {index}({column}) 조건 없이 읽는다: {wide}"
