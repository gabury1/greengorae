"""스케줄러 버킷 계산을 진짜 DB · SQS API(ElasticMQ)로 잰다 — `build` 가 조립한 consumer 가 버킷 작업
한 통을 계산해 명령을 기록하고, 그 id 를 자동 큐에 한 통으로 싣는다.

- 버킷 한 통 → 명령 한 행(대기 · 그 틱 시각) · 자동 큐에 `scheduled` 한 통
- 같은 버킷이 한 번 더 와도 명령은 하나다. 아직 대기라 그 id 를 다시 싣는다

보내는 것(자동 큐 → 허브)은 제어 워커 몫이라 여기서 재지 않는다.
DB 는 `TEMPIO_TEST_DATABASE_URL`, SQS 는 `TEMPIO_TEST_SQS_ENDPOINT_URL`. 없으면 skip,
`TEMPIO_REQUIRE_DB=1` · `TEMPIO_REQUIRE_SQS=1` 이면 실패한다.
"""

from __future__ import annotations

import os
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text

from app.common.config import Settings
from app.core.adapters.outbound.queue.sqs_job_queue import SqsJobQueue
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.ports.contracts.control_job import ControlJob, ScheduledControlJob
from app.core.ports.contracts.schedule_job import ScheduleBucketJob
from app.entrypoints.scheduler.build import build
from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices

ENDPOINT_ENV = "TEMPIO_TEST_SQS_ENDPOINT_URL"
REQUIRE_ENV = "TEMPIO_REQUIRE_SQS"

STORE_ID = UUID("019700ff-0000-7000-8000-0000000005a1")
ZONE_ID = UUID("019700ff-0000-7000-8000-0000000005b1")
HUB_ID = UUID("019700ff-0000-7000-8000-0000000005c1")
IR_NODE_ID = UUID("019700ff-0000-7000-8000-0000000005d1")
AIRCON_ID = UUID("019700ff-0000-7000-8000-0000000005e1")
HUB_MAC = "5B:00:00:00:05:C1"
IR_NODE_MAC = "5B:00:00:00:05:D1"
PERIOD = timedelta(minutes=5)


def _endpoint_url() -> str:
    url = os.environ.get(ENDPOINT_ENV, "")
    if url:
        return url
    reason = f"{ENDPOINT_ENV} 가 없어 스케줄러 버킷 통합 테스트를 건너뛴다"
    if os.environ.get(REQUIRE_ENV) == "1":
        raise RuntimeError(f"{REQUIRE_ENV}=1 — {reason}")
    pytest.skip(reason)


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL, required_tables={"device_commands": "20261103_0001_command_numbers"}
    )
    _cleanup(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                "insert into stores (id, name, address, region, store_type, status) "
                "values (:id, '버킷 계산 매장', '주소', '지역', 'CAFE', 'ACTIVE')"
            ),
            {"id": str(STORE_ID)},
        )
        conn.execute(
            text("insert into zones (id, store_id, name) values (:id, :store, '홀')"),
            {"id": str(ZONE_ID), "store": str(STORE_ID)},
        )
        # 요일마다 00:00 에 24도 — 언제 돌아도 그 값이 지금을 지배한다.
        for iso_weekday in range(1, 8):
            conn.execute(
                text(
                    "insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c, kind) "
                    "values (:zone, :day, '00:00', 24, 'SETPOINT')"
                ),
                {"zone": str(ZONE_ID), "day": iso_weekday},
            )
        seed_devices(conn, (HUB_MAC, "HUB"), (IR_NODE_MAC, "IR_NODE"))
        conn.execute(
            text(
                "insert into hubs (id, store_id, name, mac_address, firmware_version, status, last_seen_at) "
                "values (:id, :store, '허브', :mac, '1.0.0', 'ONLINE', now())"
            ),
            {"id": str(HUB_ID), "store": str(STORE_ID), "mac": HUB_MAC},
        )
        conn.execute(
            text(
                "insert into aircons (id, store_id, zone_id, name, brand, protocol, rated_kw, status) "
                "values (:id, :store, :zone, '홀 에어컨', 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')"
            ),
            {"id": str(AIRCON_ID), "store": str(STORE_ID), "zone": str(ZONE_ID)},
        )
        conn.execute(
            text(
                "insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status, "
                "last_seen_at) values (:id, :aircon, :hub, :mac, 'IR_NODE', '1.0.0', 'ONLINE', now())"
            ),
            {"id": str(IR_NODE_ID), "aircon": str(AIRCON_ID), "hub": str(HUB_ID), "mac": IR_NODE_MAC},
        )
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        conn.execute(text("delete from device_commands where hub_id = :hub"), {"hub": str(HUB_ID)})
        conn.execute(text("delete from nodes where id = :id"), {"id": str(IR_NODE_ID)})
        conn.execute(text("delete from aircons where id = :id"), {"id": str(AIRCON_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        purge_devices(conn, HUB_MAC, IR_NODE_MAC)
        conn.execute(text("delete from zone_schedules where zone_id = :id"), {"id": str(ZONE_ID)})
        conn.execute(text("delete from zones where id = :id"), {"id": str(ZONE_ID)})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


@pytest.fixture()
def queues():
    client = make_sqs_client(endpoint_url=_endpoint_url(), region="elasticmq", read_timeout_seconds=10)
    urls = [
        client.create_queue(QueueName=f"scheduler-{queue}-{uuid4().hex[:10]}")["QueueUrl"]
        for queue in ("trigger", "bucket", "auto")
    ]
    try:
        yield tuple(SqsMessageQueue(client=client, queue_url=url) for url in urls)
    finally:
        for url in urls:
            client.delete_queue(QueueUrl=url)


def _boundary() -> datetime:
    seconds = PERIOD.total_seconds()
    return datetime.fromtimestamp(datetime.now(UTC).timestamp() // seconds * seconds, tz=UTC)


def _scheduled(auto: SqsMessageQueue) -> list[ScheduledControlJob]:
    messages = auto.dequeue(10, 1)
    auto.complete([message.handle for message in messages])
    return [ControlJob.from_json(message.body) for message in messages]


@pytest.mark.asyncio
async def test_a_bucket_records_its_commands_and_puts_their_ids_on_the_auto_queue(engine, queues) -> None:
    trigger, bucket, auto = queues
    consumer = build(
        Settings(database_url=DB_URL, scheduler_wait_seconds=1, zone_schedule_tick_seconds=300),
        schedule_trigger=trigger,
        schedule_bucket=bucket,
        auto_command=auto,
    )
    tick_at = _boundary()
    job = ScheduleBucketJob(tick_at=tick_at, buckets=1, k=0)

    await SqsJobQueue(schedule_bucket=bucket).enqueue(job)
    await consumer.run_once()
    (first,) = _scheduled(auto)

    with engine.connect() as conn:
        rows = conn.execute(
            text("select id, status, tick_at, source from device_commands where aircon_id = :id"),
            {"id": str(AIRCON_ID)},
        ).all()
    assert [(row.id, row.status, row.tick_at, row.source) for row in rows] == [
        (first.command_ids[0], "PENDING", tick_at, "AUTO")
    ]
    assert (first.tick_at, first.k, first.part) == (tick_at, 0, 0)

    # 같은 버킷이 한 번 더 온다 — 명령은 하나 그대로이고, 아직 대기라 같은 id 를 다시 싣는다.
    await SqsJobQueue(schedule_bucket=bucket).enqueue(job)
    await consumer.run_once()
    (again,) = _scheduled(auto)

    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from device_commands where aircon_id = :id"), {"id": str(AIRCON_ID)}
        ).scalar_one()
    assert count == 1
    assert again.command_ids == first.command_ids
