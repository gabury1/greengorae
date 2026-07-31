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

from app.core.adapters.outbound.persistence.postgres_control_zone_queries import (
    PostgresControlZoneQueries,
)
from app.core.adapters.outbound.persistence.postgres_feedback_queries import (
    PostgresFeedbackQueries,
)
from app.core.adapters.outbound.persistence.postgres_feedback_repository import (
    PostgresFeedbackRepository,
)
from app.core.adapters.outbound.persistence.postgres_insights_queries import (
    PostgresInsightsQueries,
)

from tests.integration.conftest import make_integration_engine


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
        for hub_id, store_id in ((HUB_ID, STORE_ID), (OTHER_HUB_ID, OTHER_STORE_ID)):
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
        conn.execute(
            text("delete from control_policies where store_id = any(cast(:ids as uuid[]))"),
            {"ids": store_ids},
        )
        conn.execute(
            text("delete from aircons where store_id = any(cast(:ids as uuid[]))"),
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


def _insert_acked_command(
    engine,
    *,
    aircon_id: UUID,
    acked_min_ago: int,
    created_min_ago: int | None = None,
) -> UUID:
    """ACKED 기기 명령 1건. ck_device_commands_acked_at/sent_at 때문에 두 시각 모두 채운다.

    `created_min_ago`를 따로 주면 발행 시각과 ACK 시각을 어긋나게 둘 수 있다 —
    최근 이벤트 목록이 둘 중 어느 쪽으로 정렬되는지 가르는 데 쓴다.
    """
    command_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into device_commands (
                    id, aircon_id, command_type, payload, source, status,
                    sent_at, acked_at, created_at
                )
                values (
                    :id, :aircon_id, 'IR_SEND', '{"power": "OFF"}'::jsonb,
                    'SYSTEM', 'ACKED',
                    now() - make_interval(mins => :created_min_ago),
                    now() - make_interval(mins => :acked_min_ago),
                    now() - make_interval(mins => :created_min_ago)
                )
                """
            ),
            {
                "id": str(command_id),
                "aircon_id": str(aircon_id),
                "acked_min_ago": acked_min_ago,
                "created_min_ago": acked_min_ago if created_min_ago is None else created_min_ago,
            },
        )
    return command_id


# ────────────────────────────────────────────────────────────────────────────
# PostgresFeedbackRepository.create_comfort_feedback
# ────────────────────────────────────────────────────────────────────────────


def _record_feedback(
    feedback_type: FeedbackType = FeedbackType.TOO_HOT,
    *,
    now: datetime | None = None,
) -> ComfortFeedback:
    """포트 입력 엔티티 — 생성 정본은 이 팩토리 하나다(식별자·어휘가 여기서 온다)."""
    return ComfortFeedback.record(
        store_id=STORE_ID,
        member_id=MEMBER_ID,
        feedback_type=feedback_type,
        now=now or datetime.now(timezone.utc),
    )


def test_create_comfort_feedback_row_survives_session_close(engine):
    """저장된 피드백이 **다른 엔진**에서 보인다 — 명시 커밋이 실제로 일어났다는 뜻.

    S4-3에서 이 메서드의 실행 의미가 `engine.begin()`(블록 종료 시 자동 커밋)에서
    `session_factory()` + 명시 `session.commit()`으로 바뀌었다. 커밋이 빠지면
    Session.close()의 암묵 rollback으로 INSERT가 사라지는데, 반환값은 그대로라
    호출부(POST /api/v1/mobile/feedback)는 201을 낸다. 되읽기만이 그 차이를 본다.
    """
    recorded = _record_feedback()
    write_engine = _make_engine()
    try:
        repo = PostgresFeedbackRepository(sessionmaker(write_engine))
        feedback = repo.create_comfort_feedback(recorded)
    finally:
        write_engine.dispose()

    assert feedback.id == recorded.id  # 식별자는 엔티티가 들고 온다(어댑터가 안 만든다)
    assert feedback.store_id == STORE_ID
    assert feedback.member_id == MEMBER_ID
    assert feedback.feedback_type == "TOO_HOT"

    with engine.connect() as conn:  # 시드용 엔진 — 쓰기 세션과 별개 커넥션 풀
        persisted = (
            conn.execute(
                text(
                    """
                    select store_id, member_id, feedback_type, created_at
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
    assert persisted["feedback_type"] == "TOO_HOT"
    assert persisted["created_at"] == feedback.created_at


def test_comfort_feedback_entity_rejects_unknown_type_before_the_db_sees_it():
    """어휘 정본은 엔티티다 — 목록 밖 값은 `record` 에서 끝나고 DB 까지 못 간다.

    전에는 세 인자가 전부 `str` 이라 이 값이 그대로 INSERT 됐고, 거절은 DB CHECK 의
    IntegrityError 뿐이었다(아래 테스트가 그 백스톱이 아직 살아 있는지 잰다).
    """
    with pytest.raises(ValueError):
        _record_feedback("TOO_LOUD")  # type: ignore[arg-type]


def test_create_comfort_feedback_rejects_unknown_feedback_type(engine):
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
            repo.create_comfort_feedback(smuggled)
    finally:
        write_engine.dispose()

    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from comfort_feedback where store_id = :id"),
            {"id": str(STORE_ID)},
        ).scalar_one()
    assert count == 0


def test_create_comfort_feedback_stamps_created_at_with_the_db_clock(engine):
    """**엔티티가 들고 온 `created_at` 을 저장소가 쓰지 않는다**(clock 규약 §6).

    회귀 그물이다. `.values()` 에 `created_at=feedback.created_at` 을 한 줄 더하면 —
    즉 "통일 누락"으로 보고 옮기면 — 여기가 빨개진다. 그 컬럼은 30분 중지 창 비교
    (`latest_pause` 가 `>= now() - make_interval(…)`)와 `device_commands` 와의
    union_all 커서에 매여 있어 DB 시계여야 한다.
    """
    stale = datetime(2020, 1, 1, tzinfo=timezone.utc)  # 앱 시계라고 우기는 값
    recorded = _record_feedback(FeedbackType.TOO_COLD, now=stale)

    feedback = PostgresFeedbackRepository(sessionmaker(engine)).create_comfort_feedback(recorded)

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
# PostgresFeedbackQueries.list_mobile_recent_event_sources
# ────────────────────────────────────────────────────────────────────────────


def test_list_mobile_recent_event_sources_merges_both_origins_newest_first(engine):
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
    feedback = repo.create_comfort_feedback(_record_feedback(FeedbackType.TOO_COLD))

    events = queries.list_mobile_recent_event_sources(str(STORE_ID))

    assert [e.source_type for e in events] == [
        "comfort_feedback",
        "device_commands",
        "device_commands",
    ]
    assert [e.source_id for e in events] == [str(feedback.id), str(later_ack), str(earlier_ack)]
    assert events[0].feedback_type == "TOO_COLD"
    assert events[0].command_type is None
    assert events[1].command_type == "IR_SEND"
    assert events[1].command_status == "ACKED"
    assert events[1].command_source == "SYSTEM"
    assert events[1].payload == {"power": "OFF"}
    assert events[1].location == AIRCON_SENSED_LOCATION  # install_location 우선
    assert events[1].feedback_type is None


def test_list_mobile_recent_event_sources_excludes_other_store(engine):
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

    assert queries.list_mobile_recent_event_sources(str(STORE_ID)) == []
    assert len(queries.list_mobile_recent_event_sources(str(OTHER_STORE_ID))) == 2


# ────────────────────────────────────────────────────────────────────────────
# PostgresControlZoneQueries.get_store_zone_temperatures
# ────────────────────────────────────────────────────────────────────────────


def test_get_store_zone_temperatures_returns_latest_reading_per_aircon(engine):
    """리딩 있는 에어컨만, 최신 리딩 값으로 나온다.

    - AIRCON_QUIET: SENSOR_NODE는 페어링돼 있으나 리딩 0건 → 목록에서 빠진다.
    - AIRCON_SENSED: 30분 전 21.0과 1분 전 26.5 중 ORDER BY measured_at DESC로 26.5.
    - 타 매장 에어컨의 리딩은 a.store_id 조건으로 제외된다.
    """
    repo = PostgresControlZoneQueries(sessionmaker(engine))
    _insert_reading(engine, NODE_SENSED_ID, temperature=21.0, minutes_ago=30)
    _insert_reading(engine, NODE_SENSED_ID, temperature=26.5, minutes_ago=1)
    _insert_reading(engine, OTHER_NODE_ID, temperature=99.9, minutes_ago=1)

    zones = repo.get_store_zone_temperatures(str(STORE_ID))

    assert zones == [{"name": AIRCON_SENSED_NAME, "temp": 26.5}]


def test_get_store_zone_temperatures_returns_one_row_per_aircon(engine):
    """같은 에어컨에 SENSOR_NODE가 둘이어도 DISTINCT ON (a.id)로 1건 — 최신 리딩 쪽."""
    repo = PostgresControlZoneQueries(sessionmaker(engine))
    _insert_reading(engine, NODE_SENSED_ID, temperature=22.0, minutes_ago=10)
    _insert_reading(engine, NODE_SPARE_ID, temperature=27.5, minutes_ago=2)

    zones = repo.get_store_zone_temperatures(str(STORE_ID))

    assert zones == [{"name": AIRCON_SENSED_NAME, "temp": 27.5}]


def test_get_store_zone_temperatures_empty_without_readings(engine):
    """리딩이 하나도 없으면 빈 목록 — 시드된 에어컨 3대만으로는 항목이 생기지 않는다."""
    repo = PostgresControlZoneQueries(sessionmaker(engine))

    assert repo.get_store_zone_temperatures(str(STORE_ID)) == []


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

    assert exc.value.error_code is StoreErrorCode.DASHBOARD_STORE_NOT_FOUND
