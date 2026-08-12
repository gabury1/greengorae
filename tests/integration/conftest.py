"""통합테스트 공용 DB 가드.

DB를 못 쓰면 기본값은 skip이지만, 환경변수 `TEMPIO_REQUIRE_DB=1`이면 대신 예외를
던진다 — DB가 반드시 있어야 하는 환경(CI)에서 통합테스트가 전건 스킵되고도 초록으로
보이는 걸 막는다.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import NoReturn

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine

# 통합 테스트가 붙을 DB. 기본은 로컬 `tempio` 지만 **환경변수로 갈아끼울 수 있다.**
#
# WHY: 픽스처가 `_cleanup()` 으로 DELETE 를 친다. 여러 작업 갈래(워크트리)가 동시에
#      통합 테스트를 돌리면 서로의 행을 지워 **둘 다 거짓 빨간불**이 난다. 파일을
#      갈라도 DB 가 하나면 소용없다 — 병렬의 실제 경계는 여기다.
#      갈래마다 `TEMPIO_TEST_DATABASE_URL=...tempio_pN` 을 주면 격리된다.
DB_URL = os.environ.get(
    "TEMPIO_TEST_DATABASE_URL", "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"
)


REQUIRE_DB_ENV = "TEMPIO_REQUIRE_DB"


class IntegrationDatabaseUnavailable(RuntimeError):
    """`TEMPIO_REQUIRE_DB=1`인데 통합테스트용 DB를 쓸 수 없다."""


def skip_or_fail_without_db(reason: str) -> NoReturn:
    """DB 미가용을 보고한다 — `TEMPIO_REQUIRE_DB=1`이면 raise, 아니면 skip."""
    if os.environ.get(REQUIRE_DB_ENV) == "1":
        raise IntegrationDatabaseUnavailable(f"{REQUIRE_DB_ENV}=1 — {reason}")
    pytest.skip(reason)


def make_integration_engine(
    db_url: str,
    *,
    required_tables: Mapping[str, str] | None = None,
) -> Engine:
    """접속(과 필요하면 테이블 존재)을 확인한 엔진을 돌려준다.

    required_tables: 테이블명 → 없을 때 메시지에 덧붙일 메모(마이그레이션 리비전 등).
        스키마를 안 붙이면 `public`으로 본다. 이 레포엔 `runtime` 스키마도 있고
        `command_logs`가 거기 사니, 그런 테이블은
        `"runtime.command_logs"`처럼 **정규화 이름으로 넘겨라** — 안 그러면
        존재하는데도 "table not found"가 되고, `TEMPIO_REQUIRE_DB=1`에선 그게
        skip이 아니라 CI 하드 실패다.
    확인에 실패하면 `skip_or_fail_without_db`로 넘긴다.
    """
    engine = create_engine(db_url)
    missing: list[str] = []
    try:
        with engine.connect() as conn:
            conn.execute(text("select 1"))
            for table, note in (required_tables or {}).items():
                qualified = table if "." in table else f"public.{table}"
                found = conn.execute(
                    text("select to_regclass(:qualified)"), {"qualified": qualified}
                ).scalar()
                if found is None:
                    missing.append(f"{table} ({note})" if note else table)
    except Exception as exc:
        skip_or_fail_without_db(f"local postgres unavailable: {exc}")
    if missing:
        skip_or_fail_without_db("table not found: " + ", ".join(missing))
    return engine


def seed_devices(conn, *devices: tuple[str, str]) -> None:
    """배치 줄(`hubs`/`nodes`)을 손으로 심기 전에 대장(`devices`) 줄을 먼저 넣는다.

    20260813_0001 이 `hubs.mac_address`·`nodes.mac_address` 에 대장 FK 를 걸었다 — 물건이
    대장에 없으면 배치 줄이 아예 안 생긴다(그게 이 판의 요점이다: 물건은 사람이 등록하고,
    배치는 그 뒤에 붙는다). 그래서 `insert into hubs ...` 를 직접 치는 픽스처마다 이
    helper 가 한 줄 앞에 선다.

    `devices` 는 `(mac_address, device_type)` 쌍이다 — 종류까지 받는 이유는 복합 FK
    `(mac_address, node_type) → devices (mac_address, device_type)` 때문이다. 허브면
    `'HUB'`, 노드면 그 노드의 `node_type` 과 **같은 값**을 줘야 배치 줄이 선다.

    같은 MAC 을 다시 심어도 안전하다(멱등) — 앞선 실패가 남긴 잔재 위에서도 픽스처가
    서야 한다. 종류가 다르면 덮는다: 잔재가 든 옛 종류를 그대로 두면 배치 INSERT 가
    복합 FK 에 걸려 "왜 깨졌는지 안 보이는" 실패가 된다.
    """
    for mac, device_type in devices:
        conn.execute(
            text(
                """
                insert into devices (mac_address, device_type)
                values (:mac, :device_type)
                on conflict (mac_address) do update set device_type = excluded.device_type
                """
            ),
            {"mac": mac, "device_type": device_type},
        )


def purge_devices(conn, *macs: str) -> None:
    """대장 줄을 지운다 — **배치 줄을 지운 뒤에** 부른다(FK 방향이 그렇다).

    픽스처가 자기 MAC 을 안 치우면 대장에 잔재가 쌓이고, 그 잔재는 다음 실행의
    `seed_devices` 가 덮어써 조용히 살아남는다. 물건은 배치보다 오래 사는 것이 정상이지만
    테스트 DB 에서는 그 '오래 삶'이 곧 격리 실패다.
    """
    if not macs:
        return
    conn.execute(
        text("delete from devices where mac_address = any(:macs)"),
        {"macs": list(macs)},
    )
