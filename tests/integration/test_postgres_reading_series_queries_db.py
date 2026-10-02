"""구역 실측 시계열 조회(`ReadingSeriesQueries`) 실 DB 통합 테스트.

단위 테스트는 창구 쪽 대역(`tests/unit/test_zone_readings_usecase.py`)이라 *"상한과 부재를
어느 어휘로 접는가"* 까지만 본다 — 눈금을 실제로 `date_bin` 이 가르는지, 구역에 걸린
노드 **둘**의 리딩을 한 눈금에 함께 접는지, 노드를 옮긴 뒤에도 옛 리딩이 옛 구역에 남는지,
창의 두 경계가 서로 다른지, 매장 경계가 조인으로 걸리는지, 센서 노드만 세는지는 그 그물
밖이다. 이 파일이 그 자리를 맡는다.
로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip. 가드 계약(스킵/실패 조건)은
`tests/integration/conftest.py` 한 곳에 있다.

이 조회에서만 재야 하는 것이 여섯이다.

- **눈금이 실제로 갈린다.** 이 DB 에는 TimescaleDB 가 없어 `time_bucket` 대신 코어의
  `date_bin` 을 쓴다(어댑터 모듈 docstring). 함수가 바뀌었다는 사실 자체를 재는 자리가
  여기다 — 없는 함수를 부르면 SQL 은 유효해 보이고 실행에서만 터진다.
- **빈 눈금이 배열에 남는다.** 채우는 셈이 SQL 밖(파이썬)이라, 저장에 행이 없는 구간을
  실물이 정말 표본으로 세우는지는 실 DB 로만 갈린다.
- **노드 둘이 한 눈금에 함께 접힌다.** 구역 술어가 노드 하나로 좁혀지면 한 대만 잡히고,
  값이 그럴듯해서 눈으로는 안 갈린다.
- **구역은 리딩이 저장 순간 적은 존이다.** 노드를 다른 구역·매장으로 옮겨도 옛 리딩은 옛
  구역에 남고 새 구역에는 안 나온다. 지금 노드가 붙은 에어컨으로 구역을 풀어도 SQL 은
  유효하다 — 옮긴 노드의 과거가 노드를 따라가는 것으로만 드러난다.
- **창의 경계가 서로 다르다.** 시작은 포함하고 끝은 배제한다 — 경계에 정확히 선 리딩
  하나로만 갈린다.
- **경계가 조인으로 걸린다.** 남의 매장 존 id 를 넣으면 0행이어야 한다 — 술어가 빠져도
  SQL 은 유효하고 결과만 틀린다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 조회 구현이 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.queries.postgres_reading_series_queries import (
    PostgresReadingSeriesQueries,
)

from tests.integration.conftest import DB_URL, make_integration_engine, seed_devices


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701df-0000-7000-8000-0000000fca01")
OTHER_STORE_ID = UUID("019701df-0000-7000-8000-0000000fca02")
HUB_ID = UUID("019701df-0000-7000-8000-0000000fcb01")
OTHER_HUB_ID = UUID("019701df-0000-7000-8000-0000000fcb02")
HALL_ID = UUID("019701df-0000-7000-8000-0000000fcc01")
KITCHEN_ID = UUID("019701df-0000-7000-8000-0000000fcc02")
# 남의 매장 존. 매장 경계가 실제로 막는지를 재는 유일한 재료다.
FOREIGN_ZONE_ID = UUID("019701df-0000-7000-8000-0000000fcc03")

# 홀에 에어컨 둘 — 한 눈금에 함께 접히는지를 재는 재료다.
HALL_AIRCON_A_ID = UUID("019701df-0000-7000-8000-0000000fcd01")
HALL_AIRCON_B_ID = UUID("019701df-0000-7000-8000-0000000fcd02")
KITCHEN_AIRCON_ID = UUID("019701df-0000-7000-8000-0000000fcd03")
FOREIGN_AIRCON_ID = UUID("019701df-0000-7000-8000-0000000fcd04")

HALL_SENSOR_A_ID = UUID("019701df-0000-7000-8000-0000000fce01")
HALL_SENSOR_B_ID = UUID("019701df-0000-7000-8000-0000000fce02")
# 홀 에어컨 A 에 붙은 IR 노드. 온습도를 안 올리는 종류라 셈에서 빠져야 한다.
HALL_IR_ID = UUID("019701df-0000-7000-8000-0000000fce03")
KITCHEN_SENSOR_ID = UUID("019701df-0000-7000-8000-0000000fce04")
FOREIGN_SENSOR_ID = UUID("019701df-0000-7000-8000-0000000fce05")

# 이 파일이 심는 MAC 접두. `_cleanup` 의 대장 줄 삭제를 이 접두로 좁힌다.
_MAC_PREFIX = "df"

START = datetime(2026, 9, 1, 0, 0, tzinfo=timezone.utc)
HALF_HOUR = timedelta(minutes=30)


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={
            "sensor_readings": "20260606_0001_mvp_schema",
            "zones": "20260814_0001",
        },
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _queries(engine) -> PostgresReadingSeriesQueries:
    return PostgresReadingSeriesQueries(sessionmaker(engine))


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # 자식 → 부모 순서다.
        conn.execute(
            text(
                "delete from sensor_readings where node_id in (select id from nodes where hub_id = any(:ids))"
            ),
            {"ids": [str(HUB_ID), str(OTHER_HUB_ID)]},
        )
        conn.execute(
            text("delete from nodes where hub_id = any(:ids)"),
            {"ids": [str(HUB_ID), str(OTHER_HUB_ID)]},
        )
        conn.execute(
            text("delete from hubs where id = any(:ids)"),
            {"ids": [str(HUB_ID), str(OTHER_HUB_ID)]},
        )
        conn.execute(
            text(
                """
                delete from devices d
                where d.mac_address like :prefix
                  and not exists (select 1 from hubs h where h.mac_address = d.mac_address)
                  and not exists (select 1 from nodes n where n.mac_address = d.mac_address)
                """
            ),
            {"prefix": f"{_MAC_PREFIX}:%"},
        )
        conn.execute(
            text("delete from aircons where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        # 존은 에어컨이 참조하므로 그 뒤다(`aircons.zone_id` FK).
        conn.execute(
            text("delete from zones where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(
            text("delete from stores where id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )


def _seed(engine) -> None:
    with engine.begin() as conn:
        for store_id, name in ((STORE_ID, "시계열 매장"), (OTHER_STORE_ID, "시계열 남의 매장")):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        for zone_id, store_id, name in (
            (HALL_ID, STORE_ID, "홀"),
            (KITCHEN_ID, STORE_ID, "주방"),
            (FOREIGN_ZONE_ID, OTHER_STORE_ID, "남의 홀"),
        ):
            conn.execute(
                text("insert into zones (id, store_id, name) values (:id, :store_id, :name)"),
                {"id": str(zone_id), "store_id": str(store_id), "name": name},
            )
        for aircon_id, store_id, zone_id, name in (
            (HALL_AIRCON_A_ID, STORE_ID, HALL_ID, "홀 좌"),
            (HALL_AIRCON_B_ID, STORE_ID, HALL_ID, "홀 우"),
            (KITCHEN_AIRCON_ID, STORE_ID, KITCHEN_ID, "주방"),
            (FOREIGN_AIRCON_ID, OTHER_STORE_ID, FOREIGN_ZONE_ID, "남의 홀 에어컨"),
        ):
            conn.execute(
                text(
                    """
                    insert into aircons (id, store_id, zone_id, name, brand, protocol, status)
                    values (:id, :store_id, :zone_id, :name, 'WINIA', 'TCL112AC', 'ACTIVE')
                    """
                ),
                {
                    "id": str(aircon_id),
                    "store_id": str(store_id),
                    "zone_id": str(zone_id),
                    "name": name,
                },
            )
        for hub_id, store_id, name in (
            (HUB_ID, STORE_ID, "시계열 허브"),
            (OTHER_HUB_ID, OTHER_STORE_ID, "남의 허브"),
        ):
            # 물건이 먼저다 — 대장(`devices`)에 없는 MAC 은 배치 줄을 못 만든다(20260813_0001).
            seed_devices(conn, (_mac(hub_id), "HUB"))
            conn.execute(
                text(
                    """
                    insert into hubs (id, store_id, name, mac_address, firmware_version, status, last_seen_at)
                    values (:id, :store_id, :name, :mac, '1.0.0', 'ONLINE', now())
                    """
                ),
                {"id": str(hub_id), "store_id": str(store_id), "name": name, "mac": _mac(hub_id)},
            )
        for node_id, aircon_id, hub_id, node_type in (
            (HALL_SENSOR_A_ID, HALL_AIRCON_A_ID, HUB_ID, "SENSOR_NODE"),
            (HALL_SENSOR_B_ID, HALL_AIRCON_B_ID, HUB_ID, "SENSOR_NODE"),
            (HALL_IR_ID, HALL_AIRCON_A_ID, HUB_ID, "IR_NODE"),
            (KITCHEN_SENSOR_ID, KITCHEN_AIRCON_ID, HUB_ID, "SENSOR_NODE"),
            (FOREIGN_SENSOR_ID, FOREIGN_AIRCON_ID, OTHER_HUB_ID, "SENSOR_NODE"),
        ):
            seed_devices(conn, (_mac(node_id), node_type))
            conn.execute(
                text(
                    """
                    insert into nodes (id, aircon_id, hub_id, mac_address, node_type,
                                       firmware_version, status, last_seen_at)
                    values (:id, :aircon_id, :hub_id, :mac, :node_type, '1.0.0', 'ONLINE', now())
                    """
                ),
                {
                    "id": str(node_id),
                    "aircon_id": str(aircon_id),
                    "hub_id": str(hub_id),
                    "mac": _mac(node_id),
                    "node_type": node_type,
                },
            )


def _mac(device_id: UUID) -> str:
    return f"{_MAC_PREFIX}:{str(device_id)[-8:]}"


def _reading(
    engine,
    node_id: UUID,
    zone_id: UUID | None,
    at: datetime,
    temperature: float,
    humidity: float | None = None,
) -> None:
    """리딩 하나를 직접 심는다 — 저장소를 안 지난다(이 파일이 재는 것은 읽기다).

    `zone_id` 는 저장 순간 그 노드가 속했던 존이다. 저장 경로가 적는 값을 여기서는 손으로
    적는다 — 지금 노드가 어느 에어컨에 붙어 있는지와 따로 움직일 수 있어야 노드를 옮긴
    뒤의 조회를 잴 수 있다.
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into sensor_readings (id, node_id, zone_id, temperature, humidity, measured_at)
                values (:id, :node_id, :zone_id, :temperature, :humidity, :measured_at)
                """
            ),
            {
                "id": str(uuid4()),
                "node_id": str(node_id),
                "zone_id": str(zone_id) if zone_id else None,
                "temperature": temperature,
                "humidity": humidity,
                "measured_at": at,
            },
        )


def _unpair(engine, node_id: UUID) -> None:
    with engine.begin() as conn:
        conn.execute(text("update nodes set aircon_id = null where id = :id"), {"id": str(node_id)})


def _move_node(engine, node_id: UUID, *, aircon_id: UUID, hub_id: UUID) -> None:
    """노드를 다른 에어컨(과 그 매장의 허브)으로 옮긴다 — 이미 저장된 리딩은 손대지 않는다."""
    with engine.begin() as conn:
        conn.execute(
            text("update nodes set aircon_id = :aircon_id, hub_id = :hub_id where id = :id"),
            {"aircon_id": str(aircon_id), "hub_id": str(hub_id), "id": str(node_id)},
        )


# ---------------------------------------------------------------------------
# 눈금
# ---------------------------------------------------------------------------


def test_리딩이_눈금별로_갈려_평균으로_나온다(engine):
    """`date_bin` 이 실제로 30분씩 가른다 — 확장 없는 이 DB 에서 그 함수가 돈다는 실증이다."""
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=1), 24.0, 50.0)
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=29), 26.0, 52.0)
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=31), 30.0, 60.0)

    samples = _queries(engine).find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + timedelta(hours=1), bucket=HALF_HOUR
    )

    assert [sample.at for sample in samples] == [START, START + HALF_HOUR]
    assert samples[0].temperature_c == 25.0
    assert samples[0].humidity_percent == 51.0
    assert samples[1].temperature_c == 30.0


def test_잰_값이_없는_눈금이_배열에_두_칸_빈_채로_남는다(engine):
    """빼면 화면이 시간축을 못 세운다 — 채우는 셈이 SQL 밖이라 실물로 재야 한다."""
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=1), 24.0, 50.0)
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=61), 25.0, 51.0)

    samples = _queries(engine).find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + timedelta(hours=2), bucket=HALF_HOUR
    )

    assert len(samples) == 4
    assert samples[1].at == START + HALF_HOUR
    assert samples[1].temperature_c is None
    assert samples[1].humidity_percent is None
    assert samples[3].temperature_c is None


def test_아무것도_안_잰_구역도_눈금은_전부_나온다(engine):
    """행 0개여도 배열 길이는 창÷눈금다 — 저장 상태가 시간축을 흔들지 않는다."""
    samples = _queries(engine).find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + timedelta(hours=2), bucket=HALF_HOUR
    )

    assert len(samples) == 4
    assert all(sample.temperature_c is None for sample in samples)


def test_습도만_비어도_온도는_나온다(engine):
    """`avg` 가 NULL 을 빼고 센다 — 습도 없는 센서가 온도까지 지우지 않는다."""
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=1), 24.0, None)

    samples = _queries(engine).find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )

    assert samples[0].temperature_c == 24.0
    assert samples[0].humidity_percent is None


# ---------------------------------------------------------------------------
# 구역 귀속
# ---------------------------------------------------------------------------


def test_구역에_에어컨이_둘이면_둘이_한_눈금에_함께_접힌다(engine):
    """구역 술어가 한 노드로 좁혀지면 한 대만 잡히고 값이 그럴듯해서 눈으로는 안 갈린다."""
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=1), 22.0, 40.0)
    _reading(engine, HALL_SENSOR_B_ID, HALL_ID, START + timedelta(minutes=2), 28.0, 60.0)

    samples = _queries(engine).find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )

    # 두 대의 평균이라야 25.0 이다 — 한 대만 잡히면 22.0 이나 28.0 이 된다.
    assert samples[0].temperature_c == 25.0
    assert samples[0].humidity_percent == 50.0


def test_다른_구역의_리딩은_안_섞인다(engine):
    """구역 술어가 `sensor_readings.zone_id` 다 — 빠지면 매장 전체 평균이 한 구역 이름으로 나간다."""
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=1), 24.0, 50.0)
    _reading(engine, KITCHEN_SENSOR_ID, KITCHEN_ID, START + timedelta(minutes=1), 34.0, 70.0)

    samples = _queries(engine).find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )

    assert samples[0].temperature_c == 24.0


def test_노드를_다른_구역으로_옮겨도_옛_리딩은_옛_구역에_남는다(engine):
    """구역은 리딩이 저장 순간 적은 존이다 — 노드를 옮긴 뒤의 배정으로 다시 풀지 않는다.

    홀 에어컨에 붙어 있던 노드를 주방 에어컨으로 옮긴다. 옮기기 전 리딩은 홀 차트에 남고,
    옮긴 뒤 리딩만 주방 차트에 나온다.
    """
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=1), 24.0, 50.0)
    # 에어컨 하나에 센서 노드는 하나다 — 자리를 비우고 옮긴다.
    _unpair(engine, KITCHEN_SENSOR_ID)
    _move_node(engine, HALL_SENSOR_A_ID, aircon_id=KITCHEN_AIRCON_ID, hub_id=HUB_ID)
    _reading(engine, HALL_SENSOR_A_ID, KITCHEN_ID, START + timedelta(minutes=2), 34.0, 70.0)

    queries = _queries(engine)
    hall = queries.find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )
    kitchen = queries.find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=KITCHEN_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )

    assert hall[0].temperature_c == 24.0
    assert kitchen[0].temperature_c == 34.0


def test_노드를_다른_매장으로_옮겨도_옛_리딩은_옛_매장_구역에_남는다(engine):
    """노드가 남의 매장 허브·에어컨으로 옮겨 가도 옛 리딩은 옛 매장의 구역에 남는다.

    옮긴 뒤 리딩은 새 매장의 구역에만 나오고, 옛 매장 구역 차트에는 섞이지 않는다.
    """
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=1), 24.0, 50.0)
    _unpair(engine, FOREIGN_SENSOR_ID)
    _move_node(engine, HALL_SENSOR_A_ID, aircon_id=FOREIGN_AIRCON_ID, hub_id=OTHER_HUB_ID)
    _reading(engine, HALL_SENSOR_A_ID, FOREIGN_ZONE_ID, START + timedelta(minutes=2), 34.0, 70.0)

    queries = _queries(engine)
    old_store = queries.find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )
    new_store = queries.find_zone_reading_buckets(
        store_id=OTHER_STORE_ID, zone_id=FOREIGN_ZONE_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )

    assert old_store[0].temperature_c == 24.0
    assert new_store[0].temperature_c == 34.0


def test_센서_노드가_아닌_노드의_리딩은_안_센다(engine):
    """IR 노드는 온습도를 안 올린다 — 술어가 빠지면 그 노드가 평균에 섞인다."""
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=1), 24.0, 50.0)
    _reading(engine, HALL_IR_ID, HALL_ID, START + timedelta(minutes=1), 40.0, 90.0)

    samples = _queries(engine).find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )

    assert samples[0].temperature_c == 24.0


# ---------------------------------------------------------------------------
# 창의 경계
# ---------------------------------------------------------------------------


def test_창의_시작은_포함하고_끝은_배제한다(engine):
    """이어 붙인 두 창이 경계의 리딩을 두 번 세지 않는다 — 경계에 정확히 선 값으로만 갈린다."""
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START, 21.0, 41.0)
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + HALF_HOUR, 31.0, 61.0)

    samples = _queries(engine).find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )

    assert len(samples) == 1
    assert samples[0].temperature_c == 21.0


def test_창_밖의_리딩은_안_들어온다(engine):
    """창 술어가 원본 컬럼에 걸린다 — 빠지면 그 노드의 전 기간이 첫 눈금으로 몰린다."""
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START - timedelta(minutes=1), 40.0, 90.0)
    _reading(engine, HALL_SENSOR_A_ID, HALL_ID, START + timedelta(minutes=1), 24.0, 50.0)

    samples = _queries(engine).find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=HALL_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )

    assert samples[0].temperature_c == 24.0


# ---------------------------------------------------------------------------
# 매장 경계
# ---------------------------------------------------------------------------


def test_남의_매장_구역은_빈_눈금만_나온다(engine):
    """술어가 빠져도 SQL 은 유효하고 결과만 틀린다 — 그 자리를 재는 것이 이 줄이다."""
    _reading(engine, FOREIGN_SENSOR_ID, FOREIGN_ZONE_ID, START + timedelta(minutes=1), 24.0, 50.0)

    samples = _queries(engine).find_zone_reading_buckets(
        store_id=STORE_ID, zone_id=FOREIGN_ZONE_ID, start=START, end=START + HALF_HOUR, bucket=HALF_HOUR
    )

    assert len(samples) == 1
    assert samples[0].temperature_c is None
