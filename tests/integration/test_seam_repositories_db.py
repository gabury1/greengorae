"""S4-3에서 God 저장소 밖으로 나온 4메서드의 실 DB 값 경로 테스트.

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, StoreErrorCode
from app.core.domain.models import ComfortFeedback
from app.core.domain.models.feedback.enums import FeedbackType

from app.core.adapters.outbound.persistence.queries.postgres_control_aircon_queries import (
    PostgresControlAirconQueries,
)
from app.core.adapters.outbound.persistence.queries.postgres_feedback_queries import (
    PostgresFeedbackQueries,
)
from app.core.adapters.outbound.persistence.repositories.postgres_feedback_repository import (
    PostgresFeedbackRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_insights_queries import (
    PostgresInsightsQueries,
)

from tests.integration.conftest import make_integration_engine, purge_devices, seed_devices


from tests.integration.conftest import DB_URL

STORE_ID = UUID("019702bb-0000-7000-8000-0000000000a1")
OTHER_STORE_ID = UUID("019702bb-0000-7000-8000-0000000000a2")
MEMBER_ID = UUID("019702bb-0000-7000-8000-0000000000b1")
HUB_ID = UUID("019702bb-0000-7000-8000-0000000000c1")
OTHER_HUB_ID = UUID("019702bb-0000-7000-8000-0000000000c2")
AIRCON_SENSED_ID = UUID("019702bb-0000-7000-8000-0000000000d1")  # 센서 리딩 있음
AIRCON_QUIET_ID = UUID("019702bb-0000-7000-8000-0000000000d2")  # 노드는 있고 리딩 없음
AIRCON_NO_KW_ID = UUID("019702bb-0000-7000-8000-0000000000d3")  # rated_kw NULL
OTHER_AIRCON_ID = UUID("019702bb-0000-7000-8000-0000000000d4")  # 타 매장
NODE_SENSED_ID = UUID("019702bb-0000-7000-8000-0000000000e1")
NODE_SPARE_ID = UUID("019702bb-0000-7000-8000-0000000000e2")  # 같은 에어컨 두 번째 센서 노드
NODE_QUIET_ID = UUID("019702bb-0000-7000-8000-0000000000e3")
OTHER_NODE_ID = UUID("019702bb-0000-7000-8000-0000000000e4")
POLICY_ID = UUID("019702bb-0000-7000-8000-0000000000f1")

ZONE_ID = UUID("019702bb-0000-7000-8000-0000000000f2")  # 피드백 귀속 대상(본 매장)

AIRCON_SENSED_NAME = "S43 홀"
AIRCON_SENSED_LOCATION = "1층 홀 입구"


def _make_engine():
    return make_integration_engine(DB_URL)


@pytest.fixture()
def engine():
    engine = _make_engine()
    _cleanup(engine)
    _seed_base(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _seed_base(engine) -> None:
    with engine.begin() as conn:
        for store_id, name in ((STORE_ID, "S43 본 매장"), (OTHER_STORE_ID, "S43 타 매장")):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        conn.execute(
            text(
                """
                insert into members (id, email, name, oauth_provider, oauth_subject)
                values (:id, 's43@test.local', 'S43 회원', 'google', :subject)
                """
            ),
            {"id": str(MEMBER_ID), "subject": f"s43-{MEMBER_ID}"},
        )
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
                    24.0, 27.0, 25.5,
                    0.5, 300
                )
                """
            ),
            {"id": str(POLICY_ID), "store_id": str(STORE_ID)},
        )
        # 피드백이 매달릴 공간. FK(`fk_comfort_feedback_zone_id_zones`)가 실재하는 존만
        # 받으므로, 왕복 테스트가 값을 넣으려면 이 행이 먼저 있어야 한다.
        conn.execute(
            text(
                """
                insert into zones (id, store_id, name, status)
                values (:id, :store_id, 'S43 라운지', 'ACTIVE')
                """
            ),
            {"id": str(ZONE_ID), "store_id": str(STORE_ID)},
        )
        for hub_id, store_id in ((HUB_ID, STORE_ID), (OTHER_HUB_ID, OTHER_STORE_ID)):
            # 물건이 먼저다 — 대장(`devices`)에 없는 MAC 은 배치 줄을 못 만든다(20260813_0001).
            seed_devices(conn, (f"S43:{str(hub_id)[-8:]}", "HUB"))
            conn.execute(
                text(
                    """
                    insert into hubs (id, store_id, name, mac_address, firmware_version, status, last_seen_at)
                    values (:id, :store_id, 'S43 허브', :mac, '1.0.0', 'ONLINE', now())
                    """
                ),
                {"id": str(hub_id), "store_id": str(store_id), "mac": f"S43:{str(hub_id)[-8:]}"},
            )
        for aircon_id, store_id, name, location, rated_kw in (
            (AIRCON_SENSED_ID, STORE_ID, AIRCON_SENSED_NAME, AIRCON_SENSED_LOCATION, 2.5),
            (AIRCON_QUIET_ID, STORE_ID, "S43 창가", None, 3.5),
            (AIRCON_NO_KW_ID, STORE_ID, "S43 정격미상", None, None),
            (OTHER_AIRCON_ID, OTHER_STORE_ID, "S43 타매장 홀", None, 2.5),
        ):
            conn.execute(
                text(
                    """
                    insert into aircons (
                        id, store_id, name, brand, protocol, rated_kw, install_location, status
                    )
                    values (:id, :store_id, :name, 'WINIA', 'TCL112AC', :rated_kw, :location, 'ACTIVE')
                    """
                ),
                {
                    "id": str(aircon_id),
                    "store_id": str(store_id),
                    "name": name,
                    "location": location,
                    "rated_kw": rated_kw,
                },
            )
        for node_id, aircon_id, hub_id, status in (
            (NODE_SENSED_ID, AIRCON_SENSED_ID, HUB_ID, "ONLINE"),
            # uq_nodes_active_aircon_type: (aircon_id, node_type)는 ONLINE/PROVISIONING에서만
            # 유일 — 같은 에어컨의 두 번째 SENSOR_NODE는 OFFLINE이어야 들어간다.
            (NODE_SPARE_ID, AIRCON_SENSED_ID, HUB_ID, "OFFLINE"),
            (NODE_QUIET_ID, AIRCON_QUIET_ID, HUB_ID, "ONLINE"),
            (OTHER_NODE_ID, OTHER_AIRCON_ID, OTHER_HUB_ID, "ONLINE"),
        ):
            seed_devices(conn, (f"S43:{str(node_id)[-8:]}", "SENSOR_NODE"))
            conn.execute(
                text(
                    """
                    insert into nodes (
                        id, aircon_id, hub_id, mac_address, node_type, firmware_version, status, last_seen_at
                    )
                    values (:id, :aircon_id, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', :status, now())
                    """
                ),
                {
                    "id": str(node_id),
                    "aircon_id": str(aircon_id),
                    "hub_id": str(hub_id),
                    "mac": f"S43:{str(node_id)[-8:]}",
                    "status": status,
                },
            )


def _cleanup(engine) -> None:
    """이 파일이 시드한 행만 지운다 — 매장/회원 두 축으로 좁혀 타 테스트 데이터를 건드리지 않는다."""
    store_ids = [str(STORE_ID), str(OTHER_STORE_ID)]
    with engine.begin() as conn:
        conn.execute(
            text("delete from comfort_feedback where store_id = any(cast(:ids as uuid[]))"),
            {"ids": store_ids},
        )
        conn.execute(
            text("delete from comfort_feedback where member_id = :member_id"),
            {"member_id": str(MEMBER_ID)},
        )
        conn.execute(
            text(
                """
                delete from device_commands
                where aircon_id in (
                        select id from aircons where store_id = any(cast(:ids as uuid[]))
                      )
                """
            ),
            {"ids": store_ids},
        )
        conn.execute(
            text(
                """
                delete from sensor_readings
                where node_id in (
                    select id from nodes where hub_id = any(cast(:hub_ids as uuid[]))
                )
                """
            ),
            {"hub_ids": [str(HUB_ID), str(OTHER_HUB_ID)]},
        )
        conn.execute(
            text("delete from nodes where hub_id = any(cast(:hub_ids as uuid[]))"),
            {"hub_ids": [str(HUB_ID), str(OTHER_HUB_ID)]},
        )
        conn.execute(
            text("delete from hubs where id = any(cast(:hub_ids as uuid[]))"),
            {"hub_ids": [str(HUB_ID), str(OTHER_HUB_ID)]},
        )
        # 배치 줄을 지운 뒤 대장 줄 — FK 방향이 그렇다.
        purge_devices(
            conn,
            *(f"S43:{str(hub_id)[-8:]}" for hub_id in (HUB_ID, OTHER_HUB_ID)),
            *(
                f"S43:{str(node_id)[-8:]}"
                for node_id in (NODE_SENSED_ID, NODE_SPARE_ID, NODE_QUIET_ID, OTHER_NODE_ID)
            ),
        )
        conn.execute(
            text("delete from control_policies where store_id = any(cast(:ids as uuid[]))"),
            {"ids": store_ids},
        )
        conn.execute(
            text("delete from aircons where store_id = any(cast(:ids as uuid[]))"),
            {"ids": store_ids},
        )
        # 존은 그것을 가리키던 것들(피드백·에어컨)이 사라진 뒤에 지운다 — FK 방향이 그렇다.
        conn.execute(
            text("delete from zones where store_id = any(cast(:ids as uuid[]))"),
            {"ids": store_ids},
        )
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})
        conn.execute(
            text("delete from stores where id = any(cast(:ids as uuid[]))"),
            {"ids": store_ids},
        )


def _insert_reading(engine, node_id: UUID, temperature: float, minutes_ago: int) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into sensor_readings (id, node_id, temperature, humidity, measured_at)
                values (:id, :node_id, :temperature, 50.0, now() - make_interval(mins => :minutes_ago))
                """
            ),
            {
                "id": str(uuid4()),
                "node_id": str(node_id),
                "temperature": temperature,
                "minutes_ago": minutes_ago,
            },
        )


_INSERT_COMMAND_SQL = text(
    """
    insert into device_commands (
        id, aircon_id, command_type, payload, source, status,
        sent_at, acked_at, created_at
    )
    values (
        :id, :aircon_id, :command_type, '{"power": "OFF"}'::jsonb,
        'SYSTEM', :status,
        now() - make_interval(mins => :created_min_ago),
        case when :status = 'ACKED'
             then now() - make_interval(mins => :acked_min_ago)
        end,
        now() - make_interval(mins => :created_min_ago)
    )
    """
)


def _insert_command(
    engine,
    *,
    aircon_id: UUID,
    acked_min_ago: int,
    created_min_ago: int | None = None,
    command_type: str = "IR_SEND",
    status: str = "ACKED",
) -> UUID:
    """기기 명령 1건. ck_device_commands_acked_at/sent_at 때문에 시각을 상태에 맞춰 채운다.

    `created_min_ago`를 따로 주면 발행 시각과 ACK 시각을 어긋나게 둘 수 있다 —
    최근 이벤트 목록이 둘 중 어느 쪽으로 정렬되는지 가르는 데 쓴다.

    `status`/`command_type` 을 열어 둔 이유는 **표시 대상이 아닌 행**을 심기 위해서다.
    ACK 안 된 명령(`SENT`)과 IR 발사가 아닌 명령(`IR_TIMING`)이 그 둘이고, 그것들이
    결과에서 빠지는 것 **그리고 페이지 칸을 안 먹는 것**을 아래에서 실 DB 로 잰다.
    ACKED 가 아니면 `acked_at` 은 NULL 이라 정렬 시각이 `created_at` 으로 접힌다.
    """
    command_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            _INSERT_COMMAND_SQL,
            {
                "id": str(command_id),
                "aircon_id": str(aircon_id),
                "command_type": command_type,
                "status": status,
                "acked_min_ago": acked_min_ago,
                "created_min_ago": acked_min_ago if created_min_ago is None else created_min_ago,
            },
        )
    return command_id


def _insert_acked_command(engine, **kwargs) -> UUID:
    return _insert_command(engine, status="ACKED", **kwargs)


def _insert_acked_commands_at_one_instant(engine, *, aircon_id: UUID, count: int) -> set[str]:
    """같은 트랜잭션에서 여러 건 — `now()` 가 트랜잭션 시작 시각이라 `acked_at` 이 **정확히 같다**.

    동점을 일부러 만든다. 정렬이 `created_at` 하나뿐이면 이 행들의 앞뒤가 질의마다 달라질 수
    있고(Postgres 는 안정 정렬을 약속하지 않는다), 그러면 offset 페이지 경계에서 행이
    겹치거나 빠진다. 어댑터가 `source_type, source_id` 로 동점을 깨는 이유가 그것이다.
    """
    ids = [uuid4() for _ in range(count)]
    with engine.begin() as conn:
        for command_id in ids:
            conn.execute(
                _INSERT_COMMAND_SQL,
                {
                    "id": str(command_id),
                    "aircon_id": str(aircon_id),
                    "command_type": "IR_SEND",
                    "status": "ACKED",
                    "acked_min_ago": 10,
                    "created_min_ago": 10,
                },
            )
    return {str(command_id) for command_id in ids}


# ────────────────────────────────────────────────────────────────────────────
# PostgresFeedbackRepository.create (배치표 §8 C 슬롯 · 구 `create_comfort_feedback`)
# ────────────────────────────────────────────────────────────────────────────


def _record_feedback(
    feedback_type: FeedbackType = FeedbackType.TOO_HOT,
    *,
    now: datetime | None = None,
    zone_id: UUID | None = None,
) -> ComfortFeedback:
    """포트 입력 엔티티 — 생성 정본은 이 팩토리 하나다(식별자·어휘가 여기서 온다)."""
    return ComfortFeedback.record(
        store_id=STORE_ID,
        member_id=MEMBER_ID,
        feedback_type=feedback_type,
        now=now or datetime.now(timezone.utc),
        zone_id=zone_id,
    )


def test_create_feedback_row_survives_session_close(engine):
    """저장된 피드백이 **다른 엔진**에서 보인다 — 명시 커밋이 실제로 일어났다는 뜻.

    S4-3에서 이 메서드의 실행 의미가 `engine.begin()`(블록 종료 시 자동 커밋)에서
    `session_factory()` + 명시 `session.commit()`으로 바뀌었다. 커밋이 빠지면
    Session.close()의 암묵 rollback으로 INSERT가 사라지는데, 반환값은 그대로라
    호출부(POST /api/v1/mobile/feedback)는 201을 낸다. 되읽기만이 그 차이를 본다.
    """
    recorded = _record_feedback(zone_id=ZONE_ID)
    write_engine = _make_engine()
    try:
        repo = PostgresFeedbackRepository(sessionmaker(write_engine))
        feedback = repo.create(recorded)
    finally:
        write_engine.dispose()

    assert feedback.id == recorded.id  # 식별자는 엔티티가 들고 온다(어댑터가 안 만든다)
    assert feedback.store_id == STORE_ID
    assert feedback.member_id == MEMBER_ID
    assert feedback.zone_id == ZONE_ID
    assert feedback.feedback_type == "TOO_HOT"

    with engine.connect() as conn:  # 시드용 엔진 — 쓰기 세션과 별개 커넥션 풀
        persisted = (
            conn.execute(
                text(
                    """
                    select store_id, member_id, zone_id, feedback_type, created_at
                    from comfort_feedback
                    where id = :id
                    """
                ),
                {"id": str(feedback.id)},
            )
            .mappings()
            .one_or_none()
        )

    assert persisted is not None
    assert persisted["store_id"] == STORE_ID
    assert persisted["member_id"] == MEMBER_ID
    assert persisted["zone_id"] == ZONE_ID
    assert persisted["feedback_type"] == "TOO_HOT"
    assert persisted["created_at"] == feedback.created_at


def test_create_feedback_without_a_zone_stores_null(engine):
    """존을 안 실은 피드백은 `zone_id` NULL 로 들어간다 — 그것이 오늘의 정상이다.

    컬럼이 NOT NULL 로 바뀌면 여기가 `IntegrityError` 로 빨개진다. 그날 이후 존을 안 만든
    매장에서는 피드백 접수 자체가 막히므로, 그 변경의 신호가 이 자리에 있어야 한다.
    """
    feedback = PostgresFeedbackRepository(sessionmaker(engine)).create(_record_feedback())

    assert feedback.zone_id is None
    with engine.connect() as conn:
        persisted = conn.execute(
            text("select zone_id from comfort_feedback where id = :id"),
            {"id": str(feedback.id)},
        ).scalar_one_or_none()
    assert persisted is None


def test_comfort_feedback_entity_rejects_unknown_type_before_the_db_sees_it():
    """어휘 정본은 엔티티다 — 목록 밖 값은 `record` 에서 끝나고 DB 까지 못 간다.

    전에는 세 인자가 전부 `str` 이라 이 값이 그대로 INSERT 됐고, 거절은 DB CHECK 의
    IntegrityError 뿐이었다(아래 테스트가 그 백스톱이 아직 살아 있는지 잰다).
    """
    with pytest.raises(ValueError):
        _record_feedback("TOO_LOUD")  # type: ignore[arg-type]


def test_create_feedback_rejects_unknown_feedback_type(engine):
    """ck_comfort_feedback_feedback_type 밖의 값은 실 DB가 거부한다 — 단위 FakeDb는 못 잡는 경계.

    엔티티가 앞에서 막게 됐어도 **DB CHECK 는 백스톱으로 남아 있어야 한다.** 그래서
    `model_construct` 로 pydantic 검증을 일부러 우회해 목록 밖 값을 어댑터에 흘린다 —
    CHECK 가 걷히면(마이그레이션 사고 등) 이 테스트만 그것을 본다.
    """
    from sqlalchemy.exc import IntegrityError

    smuggled = ComfortFeedback.model_construct(
        id=uuid4(),
        store_id=STORE_ID,
        member_id=MEMBER_ID,
        feedback_type="TOO_LOUD",
        created_at=datetime.now(timezone.utc),
    )
    write_engine = _make_engine()
    try:
        repo = PostgresFeedbackRepository(sessionmaker(write_engine))
        with pytest.raises(IntegrityError):
            repo.create(smuggled)
    finally:
        write_engine.dispose()

    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from comfort_feedback where store_id = :id"),
            {"id": str(STORE_ID)},
        ).scalar_one()
    assert count == 0


def test_create_feedback_stamps_created_at_with_the_db_clock(engine):
    """**엔티티가 들고 온 `created_at` 을 저장소가 쓰지 않는다**(clock 규약 §6).

    회귀 그물이다. `.values()` 에 `created_at=feedback.created_at` 을 한 줄 더하면 —
    즉 "통일 누락"으로 보고 옮기면 — 여기가 빨개진다. 그 컬럼은 30분 중지 창 비교
    (`latest_pause` 가 `>= now() - make_interval(…)`)와 `device_commands` 와의
    union_all 커서에 매여 있어 DB 시계여야 한다.
    """
    stale = datetime(2020, 1, 1, tzinfo=timezone.utc)  # 앱 시계라고 우기는 값
    recorded = _record_feedback(FeedbackType.TOO_COLD, now=stale)

    feedback = PostgresFeedbackRepository(sessionmaker(engine)).create(recorded)

    assert recorded.created_at == stale  # 입력 엔티티는 그대로다(저장소가 안 건드린다)
    assert feedback.created_at != stale  # 반환은 DB 가 찍은 값이다
    with engine.connect() as conn:
        persisted, db_now = conn.execute(
            text("select created_at, now() from comfort_feedback where id = :id"),
            {"id": str(feedback.id)},
        ).one()
    assert persisted == feedback.created_at
    assert abs((db_now - persisted).total_seconds()) < 60


# ────────────────────────────────────────────────────────────────────────────
# PostgresFeedbackQueries.list_recent_event_sources
# ────────────────────────────────────────────────────────────────────────────
#
# **표시 대상 판정은 이 어댑터의 것이 아니다** — 호출측(`GetRecentEventsUsecase`)이
# 정하고, 어댑터는 받은 목록을 술어로 옮기기만 한다. 그래서 여기서 잴 것은 "무엇이 표시
# 대상인가" 가 아니라 **받은 값이 정말 SQL 술어가 되는가** 다. 파이썬에서 걸러도 같은
# *목록*이 나오지만 **페이지가 깨진다** — 그 차이는 실 DB 로만 보인다(2026-08-03: 걸러지지
# 않은 500칸을 비표시 행이 먹어 한 매장에서 표시 가능한 549건 중 481건이 어떤 페이지로도
# 안 보였다). 아래 `..._do_not_consume_page_slots` 가 그 자리다.
#
# NOTE 아래 값은 **이 파일 것**이다 — 유즈케이스 상수를 import 하지 않는다. 그러면 판정이
#    바뀔 때 이 테스트가 조용히 따라가서, 어댑터가 *무엇을 받든* 초록이 된다.
_DISPLAYABLE_STATUSES = ("ACKED",)
_DISPLAYABLE_TYPES = ("IR_SEND",)
_ALL_FEEDBACK_TYPES = ("TOO_HOT", "TOO_COLD", "PAUSE_AUTOMATION")


def _key(event) -> tuple:
    """그 행의 정렬 키 — 어댑터의 `order_by`·keyset 튜플과 같은 순서여야 한다."""
    return (event.created_at, event.source_type, event.source_id)


def _list_events(queries, store_id: UUID, **overrides):
    """표시 대상 한 페이지. 인자를 안 주면 '전부 보이는' 넉넉한 페이지다."""
    kwargs = {
        "store_id": str(store_id),
        "command_statuses": _DISPLAYABLE_STATUSES,
        "command_types": _DISPLAYABLE_TYPES,
        "feedback_types": _ALL_FEEDBACK_TYPES,
        "limit": 50,
        "after": None,
    }
    kwargs.update(overrides)
    return queries.list_recent_event_sources(**kwargs)


def test_list_recent_event_sources_merges_both_origins_newest_first(engine):
    """피드백 + 기기 명령이 한 목록으로 합쳐지고, 명령의 정렬 시각은 acked_at이다.

    두 명령의 발행 순서(60분 전 → 30분 전)와 ACK 순서(20분 전 → 5분 전)를 서로
    어긋나게 뒀다. 정렬이 created_at으로 바뀌면 두 명령의 앞뒤가 뒤집힌다.
    """
    session_factory = sessionmaker(engine)
    repo = PostgresFeedbackRepository(session_factory)
    queries = PostgresFeedbackQueries(session_factory)
    later_ack = _insert_acked_command(
        engine,
        aircon_id=AIRCON_SENSED_ID,
        created_min_ago=60,
        acked_min_ago=5,
    )
    earlier_ack = _insert_acked_command(
        engine,
        aircon_id=AIRCON_SENSED_ID,
        created_min_ago=30,
        acked_min_ago=20,
    )
    feedback = repo.create(_record_feedback(FeedbackType.TOO_COLD))

    events = _list_events(queries, STORE_ID)

    assert [e.source_type for e in events] == [
        "comfort_feedback",
        "device_commands",
        "device_commands",
    ]
    assert [e.source_id for e in events] == [str(feedback.id), str(later_ack), str(earlier_ack)]
    assert events[0].feedback_type == "TOO_COLD"
    assert events[1].payload == {"power": "OFF"}
    assert events[1].location == AIRCON_SENSED_LOCATION  # install_location 우선
    assert events[1].feedback_type is None


def test_list_recent_event_sources_excludes_other_store(engine):
    """타 매장의 피드백·명령은 섞이지 않는다."""
    queries = PostgresFeedbackQueries(sessionmaker(engine))
    _insert_acked_command(engine, aircon_id=OTHER_AIRCON_ID, acked_min_ago=1)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into comfort_feedback (id, store_id, member_id, feedback_type)
                values (:id, :store_id, :member_id, 'TOO_HOT')
                """
            ),
            {"id": str(uuid4()), "store_id": str(OTHER_STORE_ID), "member_id": str(MEMBER_ID)},
        )

    assert _list_events(queries, STORE_ID) == []
    assert len(_list_events(queries, OTHER_STORE_ID)) == 2


def test_list_recent_event_sources_filters_commands_in_sql(engine):
    """표시 대상 아닌 명령은 결과에 안 나온다 — **그리고 그 행들은 실제로 거기 있다.**

    대조군이 이 테스트의 절반이다. 안 나오는 것만 보면 "필터가 산다" 와 "INSERT 가 애초에
    안 됐다" 를 구별하지 못한다. 그래서 같은 행을 **넓힌 필터**로 다시 불러 나오는 것까지 잰다.
    """
    queries = PostgresFeedbackQueries(sessionmaker(engine))
    displayable = _insert_acked_command(engine, aircon_id=AIRCON_SENSED_ID, acked_min_ago=30)
    not_acked = _insert_command(engine, aircon_id=AIRCON_SENSED_ID, acked_min_ago=20, status="SENT")
    not_ir_send = _insert_command(
        engine, aircon_id=AIRCON_SENSED_ID, acked_min_ago=10, command_type="IR_TIMING"
    )

    shown = _list_events(queries, STORE_ID)
    assert [e.source_id for e in shown] == [str(displayable)]

    # 대조군 — 술어를 넓히면 같은 세 행이 전부 나온다(즉 위의 부재는 필터 때문이다).
    widened = _list_events(
        queries,
        STORE_ID,
        command_statuses=("ACKED", "SENT"),
        command_types=("IR_SEND", "IR_TIMING"),
    )
    assert {e.source_id for e in widened} == {
        str(displayable),
        str(not_acked),
        str(not_ir_send),
    }


def test_list_recent_event_sources_narrows_feedback_by_the_given_types(engine):
    """피드백 원천도 같다 — 준 목록만 나오고, **빈 목록이면 그 원천이 통째로 빠진다**.

    빈 시퀀스가 "전부 통과" 가 아니라 "이 원천 없음" 이라는 것은 포트 docstring 의 명시
    계약이다. `IN ()` 은 SQL 문법 오류라 SQLAlchemy 가 `false` 로 접는데, 그 접힘이 계약과
    같은 방향인지는 실 DB 로만 확인된다.
    """
    session_factory = sessionmaker(engine)
    repo = PostgresFeedbackRepository(session_factory)
    queries = PostgresFeedbackQueries(session_factory)
    hot = repo.create(_record_feedback(FeedbackType.TOO_HOT))
    cold = repo.create(_record_feedback(FeedbackType.TOO_COLD))

    both = _list_events(queries, STORE_ID)
    assert {e.source_id for e in both} == {str(hot.id), str(cold.id)}

    only_cold = _list_events(queries, STORE_ID, feedback_types=("TOO_COLD",))
    assert [e.source_id for e in only_cold] == [str(cold.id)]

    assert _list_events(queries, STORE_ID, feedback_types=()) == []


def test_non_displayable_rows_do_not_consume_page_slots(engine):
    """**이 판의 핵심**: 비표시 행이 페이지 칸을 안 먹는다.

    비표시 행 셋을 표시 대상보다 **더 최신으로** 심어 뒀다. 거르기가 자르기 뒤에 있으면
    (= 파이썬에서 거르면) `limit=1` 은 그 비표시 행 하나만 떠 와 **빈 페이지**를 낸다 —
    프로덕션에서 표시 가능한 481건이 사라진 모양이 정확히 이것이다. 거르기가 SQL 안에
    있으면 `limit` 이 표시 가능한 집합 위에서 세므로 첫 페이지에 표시 대상이 나온다.
    """
    queries = PostgresFeedbackQueries(sessionmaker(engine))
    older_displayable = _insert_acked_command(engine, aircon_id=AIRCON_SENSED_ID, acked_min_ago=60)
    for minutes, kwargs in (
        (30, {"status": "SENT"}),
        (20, {"command_type": "IR_TIMING"}),
        (10, {"status": "PENDING"}),
    ):
        _insert_command(engine, aircon_id=AIRCON_SENSED_ID, acked_min_ago=minutes, **kwargs)

    first_page = _list_events(queries, STORE_ID, limit=1)

    assert [e.source_id for e in first_page] == [str(older_displayable)]
    # 그 하나 다음부터는 비어 있다 — 비표시 행 셋이 페이지 칸을 안 먹었다는 뜻이다.
    assert _list_events(queries, STORE_ID, limit=1, after=_key(first_page[0])) == []


def test_recent_event_pages_do_not_overlap_when_timestamps_tie(engine):
    """정렬 시각이 **정확히 같은** 행들을 커서로 넘겨도 겹치거나 빠지지 않는다.

    어댑터의 `order_by(created_at desc, source_type, source_id)` 중 뒤 두 칸을 재는 자리다.
    그 둘을 빼면 동점 행의 앞뒤가 질의마다 달라질 수 있어 페이지 경계에서 행이 중복되거나
    사라진다 — 목록 하나만 보는 테스트로는 안 드러난다(정렬이 안정적일 때도 통과한다).
    """
    queries = PostgresFeedbackQueries(sessionmaker(engine))
    tied = _insert_acked_commands_at_one_instant(engine, aircon_id=AIRCON_SENSED_ID, count=5)

    paged = []
    after = None
    # NOTE 상한이 있어야 한다. 커서 술어가 죽으면 같은 페이지가 영원히 오고, 그러면 이 그물이
    # **실패가 아니라 멈춤**으로 잡힌다(CI 가 타임아웃까지 간다). 실측: keyset 술어를
    # 걷어내는 뮤테이션이 이 루프를 무한히 돌렸다(2026-08-03).
    for _ in range(len(tied) + 2):
        page = _list_events(queries, STORE_ID, limit=1, after=after)
        if not page:
            break
        paged.append(page[0].source_id)
        after = _key(page[0])
    else:
        raise AssertionError("커서가 안 나아간다 — 같은 페이지가 반복된다(keyset 술어 확인)")

    assert len(paged) == len(tied)  # 빠진 칸 없음
    assert set(paged) == tied  # 중복 없음 = 전수 일치
    assert paged == [e.source_id for e in _list_events(queries, STORE_ID)]  # 한 번에 읽은 순서와 같다


# ────────────────────────────────────────────────────────────────────────────
# PostgresControlAirconQueries.get_store_aircon_temperatures
# ────────────────────────────────────────────────────────────────────────────


def test_get_store_aircon_temperatures_returns_latest_reading_per_aircon(engine):
    """리딩 있는 에어컨만, 최신 리딩 값으로 나온다.

    - AIRCON_QUIET: SENSOR_NODE는 페어링돼 있으나 리딩 0건 → 목록에서 빠진다.
    - AIRCON_SENSED: 30분 전 21.0과 1분 전 26.5 중 ORDER BY measured_at DESC로 26.5.
    - 타 매장 에어컨의 리딩은 a.store_id 조건으로 제외된다.
    """
    repo = PostgresControlAirconQueries(sessionmaker(engine))
    _insert_reading(engine, NODE_SENSED_ID, temperature=21.0, minutes_ago=30)
    _insert_reading(engine, NODE_SENSED_ID, temperature=26.5, minutes_ago=1)
    _insert_reading(engine, OTHER_NODE_ID, temperature=99.9, minutes_ago=1)

    aircons = repo.get_store_aircon_temperatures(str(STORE_ID))

    assert [(a.aircon_name, a.temperature_c) for a in aircons] == [(AIRCON_SENSED_NAME, 26.5)]


def test_get_store_aircon_temperatures_returns_one_row_per_aircon(engine):
    """같은 에어컨에 SENSOR_NODE가 둘이어도 DISTINCT ON (a.id)로 1건 — 최신 리딩 쪽."""
    repo = PostgresControlAirconQueries(sessionmaker(engine))
    _insert_reading(engine, NODE_SENSED_ID, temperature=22.0, minutes_ago=10)
    _insert_reading(engine, NODE_SPARE_ID, temperature=27.5, minutes_ago=2)

    aircons = repo.get_store_aircon_temperatures(str(STORE_ID))

    assert [(a.aircon_name, a.temperature_c) for a in aircons] == [(AIRCON_SENSED_NAME, 27.5)]


def test_get_store_aircon_temperatures_skips_inactive_aircons(engine):
    """철거·교체된 에어컨은 리딩이 있어도 목록으로 안 샌다.

    NOTE 이 필터가 형제 조회 넷에는 있고 여기만 빠져 있었다(2026-08-03). 그물도 없어서
    지워도 전 스위트가 초록이었다 — 뮤테이션 M4 가 그것을 드러냈다.
    """
    repo = PostgresControlAirconQueries(sessionmaker(engine))
    _insert_reading(engine, NODE_SENSED_ID, temperature=26.5, minutes_ago=1)
    with engine.begin() as conn:
        conn.execute(
            text("update aircons set status = 'INACTIVE' where id = :id"),
            {"id": str(AIRCON_SENSED_ID)},
        )

    assert repo.get_store_aircon_temperatures(str(STORE_ID)) == []


def test_get_store_aircon_temperatures_empty_without_readings(engine):
    """리딩이 하나도 없으면 빈 목록 — 시드된 에어컨 3대만으로는 항목이 생기지 않는다."""
    repo = PostgresControlAirconQueries(sessionmaker(engine))

    assert repo.get_store_aircon_temperatures(str(STORE_ID)) == []


# ────────────────────────────────────────────────────────────────────────────
# PostgresInsightsQueries.get_dashboard_savings_estimate_inputs
# ────────────────────────────────────────────────────────────────────────────


def test_savings_estimate_inputs_counts_active_aircons_and_has_no_candidates(engine):
    """활성 에어컨만 세고, 절감 후보는 항상 비어 있다.

    후보를 만들던 자동제어 판단 이력이 사라졌다 — 그래서 이 저장소는 이제 "몇 대인가"
    만 답한다. 후보가 다시 채워지려면 근거를 만드는 쪽(자동제어)이 먼저 붙어야 한다.
    """
    repo = PostgresInsightsQueries(sessionmaker(engine))

    inputs = repo.get_dashboard_savings_estimate_inputs(str(STORE_ID), "today")

    assert inputs.candidates == []
    assert inputs.active_ac_count >= 1


def test_savings_estimate_inputs_raises_for_unknown_store(engine):
    """매장 부재는 반환값이 아니라 도메인 예외로 확정한다(포트 계약)."""
    repo = PostgresInsightsQueries(sessionmaker(engine))

    with pytest.raises(AppException) as exc:
        repo.get_dashboard_savings_estimate_inputs(str(uuid4()), "today")

    assert exc.value.error_code is StoreErrorCode.STORE_NOT_FOUND
