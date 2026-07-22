"""S4-3에서 God 저장소 밖으로 나온 4메서드의 실 DB 값 경로 테스트.

로컬 Postgres(compose)가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.
"""

from __future__ import annotations

from uuid import UUID, uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.orm import sessionmaker

from app.core.adapters.outbound.persistence.postgres_control_zone_repository import (
    PostgresControlZoneRepository,
)
from app.core.adapters.outbound.persistence.postgres_feedback_repository import (
    PostgresFeedbackRepository,
)
from app.core.adapters.outbound.persistence.postgres_insights_repository import (
    PostgresInsightsRepository,
)

from tests.integration.conftest import make_integration_engine


DB_URL = "postgresql+psycopg://tempio:tempio@localhost:5432/tempio"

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
                   or decision_id in (
                        select id from control_decisions where store_id = any(cast(:ids as uuid[]))
                      )
                """
            ),
            {"ids": store_ids},
        )
        conn.execute(
            text("delete from control_decisions where store_id = any(cast(:ids as uuid[]))"),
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


def _insert_decision(
    engine,
    *,
    aircon_id: UUID,
    reasoning: str,
    cycle_offset_min: int,
    command_issued: bool = True,
) -> UUID:
    """오늘 `date_trunc('day', now())`부터 `cycle_offset_min`분 뒤를 cycle_at으로 판단 1건 삽입.

    음수 offset이면 어제(오늘 범위 밖)가 된다.
    """
    decision_id = uuid4()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into control_decisions (
                    id, store_id, aircon_id, policy_id, cycle_at,
                    input_indoor_temp, target_temp, decided_action, reasoning, command_issued
                )
                values (
                    :id, :store_id, :aircon_id, :policy_id,
                    date_trunc('day', now()) + make_interval(mins => :cycle_offset_min),
                    26.0, 25.0, 'COOL_OFF', cast(:reasoning as jsonb), :command_issued
                )
                """
            ),
            {
                "id": str(decision_id),
                "store_id": str(STORE_ID),
                "aircon_id": str(aircon_id),
                "policy_id": str(POLICY_ID),
                "cycle_offset_min": cycle_offset_min,
                "reasoning": reasoning,
                "command_issued": command_issued,
            },
        )
    return decision_id


def _insert_acked_command(
    engine,
    *,
    decision_id: UUID | None,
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
                    id, decision_id, aircon_id, command_type, payload, source, status,
                    sent_at, acked_at, created_at
                )
                values (
                    :id, :decision_id, :aircon_id, 'IR_SEND', '{"power": "OFF"}'::jsonb,
                    :source, 'ACKED',
                    now() - make_interval(mins => :created_min_ago),
                    now() - make_interval(mins => :acked_min_ago),
                    now() - make_interval(mins => :created_min_ago)
                )
                """
            ),
            {
                "id": str(command_id),
                "decision_id": str(decision_id) if decision_id else None,
                "aircon_id": str(aircon_id),
                # ck_device_commands_auto_source: source='AUTO'는 decision_id를 요구한다.
                "source": "AUTO" if decision_id else "SYSTEM",
                "acked_min_ago": acked_min_ago,
                "created_min_ago": acked_min_ago if created_min_ago is None else created_min_ago,
            },
        )
    return command_id


# ────────────────────────────────────────────────────────────────────────────
# PostgresFeedbackRepository.create_comfort_feedback
# ────────────────────────────────────────────────────────────────────────────


def test_create_comfort_feedback_row_survives_session_close(engine):
    """저장된 피드백이 **다른 엔진**에서 보인다 — 명시 커밋이 실제로 일어났다는 뜻.

    S4-3에서 이 메서드의 실행 의미가 `engine.begin()`(블록 종료 시 자동 커밋)에서
    `session_factory()` + 명시 `session.commit()`으로 바뀌었다. 커밋이 빠지면
    Session.close()의 암묵 rollback으로 INSERT가 사라지는데, 반환값은 그대로라
    호출부(POST /api/v1/mobile/feedback)는 201을 낸다. 되읽기만이 그 차이를 본다.
    """
    write_engine = _make_engine()
    try:
        repo = PostgresFeedbackRepository(sessionmaker(write_engine))
        feedback = repo.create_comfort_feedback(str(STORE_ID), str(MEMBER_ID), "TOO_HOT")
    finally:
        write_engine.dispose()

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


def test_create_comfort_feedback_rejects_unknown_feedback_type(engine):
    """ck_comfort_feedback_feedback_type 밖의 값은 실 DB가 거부한다 — 단위 FakeDb는 못 잡는 경계."""
    from sqlalchemy.exc import IntegrityError

    write_engine = _make_engine()
    try:
        repo = PostgresFeedbackRepository(sessionmaker(write_engine))
        with pytest.raises(IntegrityError):
            repo.create_comfort_feedback(str(STORE_ID), str(MEMBER_ID), "TOO_LOUD")
    finally:
        write_engine.dispose()

    with engine.connect() as conn:
        count = conn.execute(
            text("select count(*) from comfort_feedback where store_id = :id"),
            {"id": str(STORE_ID)},
        ).scalar_one()
    assert count == 0


# ────────────────────────────────────────────────────────────────────────────
# PostgresFeedbackRepository.list_mobile_recent_event_sources
# ────────────────────────────────────────────────────────────────────────────


def test_list_mobile_recent_event_sources_merges_both_origins_newest_first(engine):
    """피드백 + 기기 명령이 한 목록으로 합쳐지고, 명령의 정렬 시각은 acked_at이다.

    두 명령의 발행 순서(60분 전 → 30분 전)와 ACK 순서(20분 전 → 5분 전)를 서로
    어긋나게 뒀다. 정렬이 created_at으로 바뀌면 두 명령의 앞뒤가 뒤집힌다.
    """
    repo = PostgresFeedbackRepository(sessionmaker(engine))
    later_ack = _insert_acked_command(
        engine,
        decision_id=None,
        aircon_id=AIRCON_SENSED_ID,
        created_min_ago=60,
        acked_min_ago=5,
    )
    earlier_ack = _insert_acked_command(
        engine,
        decision_id=None,
        aircon_id=AIRCON_SENSED_ID,
        created_min_ago=30,
        acked_min_ago=20,
    )
    feedback = repo.create_comfort_feedback(str(STORE_ID), str(MEMBER_ID), "TOO_COLD")

    events = repo.list_mobile_recent_event_sources(str(STORE_ID))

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
    repo = PostgresFeedbackRepository(sessionmaker(engine))
    _insert_acked_command(engine, decision_id=None, aircon_id=OTHER_AIRCON_ID, acked_min_ago=1)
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

    assert repo.list_mobile_recent_event_sources(str(STORE_ID)) == []
    assert len(repo.list_mobile_recent_event_sources(str(OTHER_STORE_ID))) == 2


# ────────────────────────────────────────────────────────────────────────────
# PostgresControlZoneRepository.get_store_zone_temperatures
# ────────────────────────────────────────────────────────────────────────────


def test_get_store_zone_temperatures_returns_latest_reading_per_aircon(engine):
    """리딩 있는 에어컨만, 최신 리딩 값으로 나온다.

    - AIRCON_QUIET: SENSOR_NODE는 페어링돼 있으나 리딩 0건 → 목록에서 빠진다.
    - AIRCON_SENSED: 30분 전 21.0과 1분 전 26.5 중 ORDER BY measured_at DESC로 26.5.
    - 타 매장 에어컨의 리딩은 a.store_id 조건으로 제외된다.
    """
    repo = PostgresControlZoneRepository(sessionmaker(engine))
    _insert_reading(engine, NODE_SENSED_ID, temperature=21.0, minutes_ago=30)
    _insert_reading(engine, NODE_SENSED_ID, temperature=26.5, minutes_ago=1)
    _insert_reading(engine, OTHER_NODE_ID, temperature=99.9, minutes_ago=1)

    zones = repo.get_store_zone_temperatures(str(STORE_ID))

    assert zones == [{"name": AIRCON_SENSED_NAME, "temp": 26.5}]


def test_get_store_zone_temperatures_returns_one_row_per_aircon(engine):
    """같은 에어컨에 SENSOR_NODE가 둘이어도 DISTINCT ON (a.id)로 1건 — 최신 리딩 쪽."""
    repo = PostgresControlZoneRepository(sessionmaker(engine))
    _insert_reading(engine, NODE_SENSED_ID, temperature=22.0, minutes_ago=10)
    _insert_reading(engine, NODE_SPARE_ID, temperature=27.5, minutes_ago=2)

    zones = repo.get_store_zone_temperatures(str(STORE_ID))

    assert zones == [{"name": AIRCON_SENSED_NAME, "temp": 27.5}]


def test_get_store_zone_temperatures_empty_without_readings(engine):
    """리딩이 하나도 없으면 빈 목록 — 시드된 에어컨 3대만으로는 항목이 생기지 않는다."""
    repo = PostgresControlZoneRepository(sessionmaker(engine))

    assert repo.get_store_zone_temperatures(str(STORE_ID)) == []


# ────────────────────────────────────────────────────────────────────────────
# PostgresInsightsRepository.get_dashboard_savings_estimate_inputs
# ────────────────────────────────────────────────────────────────────────────


def test_savings_estimate_inputs_dedupes_decision_with_two_acked_commands(engine):
    """같은 판단에 ACKED 명령이 2건이어도 후보는 1건 — 내부 DISTINCT ON (cd.id).

    중복이 새면 절감량이 명령 수만큼 부풀려진다.
    active_ac_count는 이 매장의 ACTIVE 에어컨 3대(_seed_base: SENSED/QUIET/NO_KW).
    """
    repo = PostgresInsightsRepository(sessionmaker(engine))
    decision_id = _insert_decision(engine, aircon_id=AIRCON_SENSED_ID, reasoning="{}", cycle_offset_min=60)
    _insert_acked_command(engine, decision_id=decision_id, aircon_id=AIRCON_SENSED_ID, acked_min_ago=10)
    _insert_acked_command(engine, decision_id=decision_id, aircon_id=AIRCON_SENSED_ID, acked_min_ago=5)

    inputs = repo.get_dashboard_savings_estimate_inputs(str(STORE_ID), "today")

    assert inputs is not None
    assert inputs.active_ac_count == 3
    assert len(inputs.candidates) == 1
    assert inputs.candidates[0].aircon_id == str(AIRCON_SENSED_ID)
    assert inputs.candidates[0].decided_action == "COOL_OFF"


def test_savings_estimate_inputs_parses_avoided_runtime_min_only_when_integer(engine):
    """`avoided_runtime_min`은 정수 문자열일 때만 값이 되고, 소수·키 없음은 None.

    SQL의 `~ '^[0-9]+$'` 분기 — 이게 무너지면 '12.5'에서 캐스트 오류로 조회 전체가 죽는다.
    후보 순서는 cycle_at asc(60/61/62분)로 고정했다.
    """
    repo = PostgresInsightsRepository(sessionmaker(engine))
    for reasoning, offset in (
        ('{"avoided_runtime_min": "12"}', 60),
        ('{"avoided_runtime_min": "12.5"}', 61),
        ('{"note": "no key"}', 62),
    ):
        decision_id = _insert_decision(
            engine, aircon_id=AIRCON_SENSED_ID, reasoning=reasoning, cycle_offset_min=offset
        )
        _insert_acked_command(engine, decision_id=decision_id, aircon_id=AIRCON_SENSED_ID, acked_min_ago=1)

    inputs = repo.get_dashboard_savings_estimate_inputs(str(STORE_ID), "today")

    assert [c.avoided_runtime_min for c in inputs.candidates] == [12, None, None]


def test_savings_estimate_inputs_keeps_aircon_without_rated_kw(engine):
    """rated_kw가 NULL인 에어컨도 후보로 남고 rated_kw만 None — 조인이 INNER라 행 자체는 있어야 한다."""
    repo = PostgresInsightsRepository(sessionmaker(engine))
    for aircon_id, offset in ((AIRCON_SENSED_ID, 60), (AIRCON_NO_KW_ID, 61)):
        decision_id = _insert_decision(
            engine, aircon_id=aircon_id, reasoning='{"avoided_runtime_min": "7"}', cycle_offset_min=offset
        )
        _insert_acked_command(engine, decision_id=decision_id, aircon_id=aircon_id, acked_min_ago=1)

    inputs = repo.get_dashboard_savings_estimate_inputs(str(STORE_ID), "today")

    assert [(c.aircon_id, c.rated_kw) for c in inputs.candidates] == [
        (str(AIRCON_SENSED_ID), 2.5),
        (str(AIRCON_NO_KW_ID), None),
    ]


def test_savings_estimate_inputs_excludes_rows_outside_today_window(engine):
    """오늘(cycle_at) + command_issued + ACKED 세 조건을 모두 만족한 판단만 후보다."""
    repo = PostgresInsightsRepository(sessionmaker(engine))
    today = _insert_decision(engine, aircon_id=AIRCON_SENSED_ID, reasoning="{}", cycle_offset_min=60)
    _insert_acked_command(engine, decision_id=today, aircon_id=AIRCON_SENSED_ID, acked_min_ago=1)

    yesterday = _insert_decision(  # 어제 23:00 — date_trunc('day', now()) 아래
        engine, aircon_id=AIRCON_SENSED_ID, reasoning="{}", cycle_offset_min=-60
    )
    _insert_acked_command(engine, decision_id=yesterday, aircon_id=AIRCON_SENSED_ID, acked_min_ago=1)

    not_issued = _insert_decision(
        engine,
        aircon_id=AIRCON_SENSED_ID,
        reasoning="{}",
        cycle_offset_min=61,
        command_issued=False,
    )
    _insert_acked_command(engine, decision_id=not_issued, aircon_id=AIRCON_SENSED_ID, acked_min_ago=1)

    pending = _insert_decision(engine, aircon_id=AIRCON_SENSED_ID, reasoning="{}", cycle_offset_min=62)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into device_commands (
                    id, decision_id, aircon_id, command_type, payload, source, status
                )
                values (:id, :decision_id, :aircon_id, 'IR_SEND', '{}'::jsonb, 'AUTO', 'PENDING')
                """
            ),
            {"id": str(uuid4()), "decision_id": str(pending), "aircon_id": str(AIRCON_SENSED_ID)},
        )

    inputs = repo.get_dashboard_savings_estimate_inputs(str(STORE_ID), "today")

    assert len(inputs.candidates) == 1


def test_savings_estimate_inputs_returns_none_for_non_today_period(engine):
    """period가 'today'가 아니면 None — 없는 매장으로도 STORE_NOT_FOUND가 아니라 None이다.

    period 분기가 매장 존재 확인보다 앞선다는 뜻. 순서가 뒤집히면 이 호출이 예외를 던진다.
    """
    repo = PostgresInsightsRepository(sessionmaker(engine))

    assert repo.get_dashboard_savings_estimate_inputs(str(STORE_ID), "week") is None
    assert repo.get_dashboard_savings_estimate_inputs(str(uuid4()), "week") is None
