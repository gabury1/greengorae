"""존(`zones`) 저장소·조회 실 DB 통합 테스트.

단위 계약 테스트(`tests/unit/test_zone_repository_contract.py`)는 세션 대역이라 SQL
문자열과 시그니처만 본다 — 컬럼 타입·제약·FK·락처럼 **DB 를 만나야 드러나는 것**이 그
그물 밖이다. 이 파일이 그 자리를 맡는다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 테이블에서만 재야 하는 것이 다섯이다.

- **이름 유니크가 부분(partial) 이다.** `(store_id, lower(name)) WHERE status='ACTIVE'` —
  대소문자가 접히고 **접은 존의 이름은 재사용된다.** 단위 테스트로는 원리상 안 보인다
  (그 술어를 아는 것은 DB 뿐이다).
- **삭제가 배정을 먼저 푼다.** `fk_aircons_zone_id_zones` 가 NO ACTION 이라, 안 풀면
  IntegrityError 로 번역 없는 500 이 된다.
- **배정이 `aircons` 정본을 지나고, 거절이 저장 전에 난다.** 존↔에어컨은 1:N 이라 배정은
  `AirconRepository.update` 의 통짜 UPDATE 한 문장이다. 남의 매장 에어컨은 그 슬롯의 잠그는
  SELECT 술어에 안 걸려 **UPDATE 가 발행되기 전에** 부재로 끝난다 — 여기서 재는 것은 그
  거절 뒤 `aircons.zone_id` 가 안 바뀌었다는 사실이다.
- **매장 경계가 락 술어 안에 있다.** 타 매장 존을 대상으로 한 U/D 가 0행으로 끝난다.
- **삭제가 존을 가리키는 참조 여섯을 전부 상대한다.** 넷은 귀속만 풀고(`aircons` ·
  `comfort_feedback` · `zone_schedule_changes` · `sensor_readings`), `zone_operation_modes` 는
  행째 지우고, `zone_schedules` 는 CASCADE 라 DB 가 지운다. **어느 것이 남고 어느 것이
  사라지는지는 실 DB 에서만 보인다** — 단위 래칫은 발행된 문장 목록까지만 재고, `ondelete` 가 실제로
  걸렸는지는 스키마가 안다.

NOTE **`required_tables` 를 반드시 넘긴다.** 마이그레이션이 안 붙은 DB 에서 이 파일이
**조용히 skip** 되면 새 저장소가 검증 0 인 채로 초록이 된다.
"""

from __future__ import annotations

from datetime import datetime, timezone
from uuid import UUID

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.queries.postgres_zone_queries import PostgresZoneQueries
from app.core.adapters.outbound.persistence.repositories.postgres_aircon_repository import (
    PostgresAirconRepository,
)
from app.core.adapters.outbound.persistence.repositories.postgres_zone_repository import (
    PostgresZoneRepository,
)
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.zone import Zone

from tests.integration.conftest import DB_URL, make_integration_engine, purge_devices, seed_devices


# 이 파일 전용 id 블록. `_cleanup` 을 이 값들로 좁혀 형제 파일의 행을 안 건드린다
# (`tests/integration/conftest.py` 의 DB_URL 주석 — 병렬의 실제 경계는 DB 다).
STORE_ID = UUID("019701ce-0000-7000-8000-000000000a01")
OTHER_STORE_ID = UUID("019701ce-0000-7000-8000-000000000a02")
AIRCON_1 = UUID("019701ce-0000-7000-8000-000000000b01")
AIRCON_2 = UUID("019701ce-0000-7000-8000-000000000b02")
AIRCON_OTHER = UUID("019701ce-0000-7000-8000-000000000b03")
# 피드백은 로그인한 매장 회원이 낸다(`comfort_feedback.member_id` NOT NULL) — 존 삭제가
# 그 귀속을 어떻게 다루는지 재려면 회원 한 명이 실재해야 한다.
MEMBER_ID = UUID("019701ce-0000-7000-8000-000000000c01")
# 센서 리딩은 노드를 가리킨다(`sensor_readings.node_id` NOT NULL) — 존 삭제가 리딩의 귀속을
# 어떻게 다루는지 재려면 허브·노드 한 벌이 실재해야 한다.
HUB_ID = UUID("019701ce-0000-7000-8000-000000000d01")
NODE_ID = UUID("019701ce-0000-7000-8000-000000000d02")
HUB_MAC = "CE:01:00:00:0D:01"
NODE_MAC = "CE:01:00:00:0D:02"

# 앱 시계가 실제로 저장되는지 보려면 **DB 시계와 확실히 다른 값**이어야 한다.
# `server_default now()` 가 메운 값과 우연히 같아 보이는 일이 없게 과거로 못박는다.
_CREATED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


@pytest.fixture()
def engine():
    engine = make_integration_engine(
        DB_URL,
        required_tables={
            "zones": "20260814_0001_add_zones",
            # 존 삭제가 이 셋을 함께 상대한다 — 없는 DB 에서 조용히 skip 되면 그 처리가
            # 검증 0 인 채로 초록이 된다.
            "zone_schedules": "20260821_0001_add_zone_schedules",
            "zone_operation_modes": "20260821_0002_add_zone_operation_modes",
            "zone_schedule_changes": "20260821_0003_add_zone_schedule_changes",
        },
    )
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # 자식 → 부모 순서다(FK 방향이 그렇다). 앞선 실패가 남긴 잔재 위에서도 픽스처가
        # 서야 하므로 존재 여부를 안 묻고 지운다.
        conn.execute(text("delete from sensor_readings where node_id = :id"), {"id": str(NODE_ID)})
        conn.execute(text("delete from nodes where id = :id"), {"id": str(NODE_ID)})
        conn.execute(text("delete from hubs where id = :id"), {"id": str(HUB_ID)})
        purge_devices(conn, HUB_MAC, NODE_MAC)
        conn.execute(
            text("delete from comfort_feedback where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(
            text("delete from zone_schedule_changes where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        for table in ("zone_operation_modes", "zone_schedules"):
            # 그 표들엔 매장 축이 없다 — 존을 거쳐 좁힌다.
            conn.execute(
                text(
                    f"delete from {table} where zone_id in (select id from zones where store_id = any(:ids))"
                ),
                {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
            )
        conn.execute(
            text("delete from aircons where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(
            text("delete from zones where store_id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )
        conn.execute(text("delete from members where id = :id"), {"id": str(MEMBER_ID)})
        conn.execute(
            text("delete from stores where id = any(:ids)"),
            {"ids": [str(STORE_ID), str(OTHER_STORE_ID)]},
        )


def _seed(engine) -> None:
    with engine.begin() as conn:
        for store_id, name in ((STORE_ID, "존 IT 매장"), (OTHER_STORE_ID, "존 IT 남의 매장")):
            conn.execute(
                text(
                    """
                    insert into stores (id, name, address, region, store_type, status)
                    values (:id, :name, '주소', '지역', 'CAFE', 'ACTIVE')
                    """
                ),
                {"id": str(store_id), "name": name},
            )
        for aircon_id, store_id, name in (
            (AIRCON_1, STORE_ID, "I1 라운지"),
            (AIRCON_2, STORE_ID, "I2 라운지"),
            (AIRCON_OTHER, OTHER_STORE_ID, "I9 남의 것"),
        ):
            conn.execute(
                text(
                    """
                    insert into aircons (id, store_id, name, brand, protocol, rated_kw, status)
                    values (:id, :store_id, :name, 'WINIA', 'TCL112AC', 2.5, 'ACTIVE')
                    """
                ),
                {"id": str(aircon_id), "store_id": str(store_id), "name": name},
            )
        conn.execute(
            text(
                """
                insert into members (id, email, name, oauth_provider, oauth_subject)
                values (:id, 'zone-it@test.local', '존 IT 회원', 'google', :subject)
                """
            ),
            {"id": str(MEMBER_ID), "subject": f"zone-it-{MEMBER_ID}"},
        )


def _repo(engine) -> PostgresZoneRepository:
    return PostgresZoneRepository(sessionmaker(engine))


def _queries(engine) -> PostgresZoneQueries:
    return PostgresZoneQueries(sessionmaker(engine))


def _zone(store_id: UUID = STORE_ID, name: str = "라운지") -> Zone:
    return Zone.provision(store_id=store_id, name=name, now=_CREATED)


def _zone_id_of(engine, aircon_id: UUID):
    with engine.connect() as conn:
        return conn.execute(
            text("select zone_id from aircons where id = :id"), {"id": str(aircon_id)}
        ).scalar()


def _attach(engine, aircon_id: UUID, zone_id: UUID, *, store_id: UUID = STORE_ID) -> Aircon:
    """배정을 실제 경로로 심는다 — `aircons` 정본의 U 슬롯이 그 컬럼의 유일한 쓰기다.

    존 저장소가 아니라 이쪽을 부르는 것이 이 판의 계약이다(존 포트에 배정 슬롯이 없다).
    """
    repo = PostgresAirconRepository(sessionmaker(engine))
    return repo.update(
        store_id=store_id, aircon_id=aircon_id, mutate=lambda aircon: aircon.enter_zone(zone_id)
    )


# ---------------------------------------------------------------------------- #
# C · R                                                                          #
# ---------------------------------------------------------------------------- #


def test_create_then_find_round_trips_every_field(engine):
    """C 가 넣은 여섯 컬럼이 R 로 그대로 돌아온다."""
    repo = _repo(engine)
    created = repo.create(_zone())

    found = repo.find(store_id=STORE_ID, zone_id=created.id)
    assert found == created
    assert found.store_id == STORE_ID
    assert found.name == "라운지"
    assert found.status is ZoneStatus.ACTIVE


def test_create_stores_the_entity_clock_not_the_database_clock(engine):
    """시각 둘은 **엔티티 값**으로 저장된다 — `server_default now()` 가 안 이긴다.

    컬럼에 기본값이 붙어 있어 `.values()` 에서 시각을 빠뜨려도 INSERT 는 성공한다. 그때
    실패는 예외가 아니라 **조용히 지금 시각으로 채워진 행**이다.
    """
    repo = _repo(engine)
    created = repo.create(_zone())

    with engine.connect() as conn:
        row = (
            conn.execute(text("select * from zones where id = :id"), {"id": str(created.id)}).mappings().one()
        )
    assert row["created_at"] == _CREATED
    assert row["updated_at"] == _CREATED
    assert row["status"] == "ACTIVE"


def test_find_does_not_cross_the_store_boundary(engine):
    repo = _repo(engine)
    created = repo.create(_zone())
    assert repo.find(store_id=OTHER_STORE_ID, zone_id=created.id) is None


def test_find_all_is_scoped_and_includes_folded_zones(engine):
    """목록은 매장 안이고, 접힌 존도 뺀 자리가 없다(거르는 축을 안 열었다)."""
    repo = _repo(engine)
    lounge = repo.create(_zone(name="라운지"))
    computer = repo.create(_zone(name="컴퓨터존"))
    repo.create(_zone(store_id=OTHER_STORE_ID, name="남의 존"))
    repo.update(
        store_id=STORE_ID,
        zone_id=computer.id,
        mutate=lambda zone: zone.deactivate(now=datetime.now(timezone.utc)),
    )

    listed = repo.find_all(store_id=STORE_ID)
    assert [zone.id for zone in listed] == [lounge.id, computer.id]
    assert listed[1].status is ZoneStatus.INACTIVE


# ---------------------------------------------------------------------------- #
# 부분 UNIQUE — DB 를 만나야 드러나는 자리                                        #
# ---------------------------------------------------------------------------- #


def test_the_same_active_name_is_rejected_case_insensitively(engine):
    """`uq_zones_store_id_name` 이 `lower(name)` 이라 표기 차이가 같은 이름으로 접힌다.

    번역이 없으므로 `IntegrityError` 가 그대로 올라온다 — 어휘(`ZoneErrorCode`)는 이미 섰지만
    이 층은 여전히 번역하지 않는다(포트 docstring: "알고 남긴 자리"). 흔한 충돌을 409 로
    접는 것은 창구의 선판정(`ZoneService.is_name_taken`)이고, 그 선판정과 저장 사이의
    경쟁은 여기 이 제약이 닫는다. 이 단언이 그 코드로 바뀌는 것은 어댑터에 번역층이 서는
    날이다.
    """
    repo = _repo(engine)
    repo.create(_zone(name="Lounge"))
    with pytest.raises(IntegrityError):
        repo.create(_zone(name="lounge"))


def test_a_folded_zone_frees_its_name(engine):
    """부분 술어(`WHERE status='ACTIVE'`)의 값 — 접은 존의 이름은 재사용할 수 있다."""
    repo = _repo(engine)
    first = repo.create(_zone(name="라운지"))
    repo.update(
        store_id=STORE_ID,
        zone_id=first.id,
        mutate=lambda zone: zone.deactivate(now=datetime.now(timezone.utc)),
    )

    again = repo.create(_zone(name="라운지"))
    assert again.id != first.id
    assert len(repo.find_all(store_id=STORE_ID)) == 2


def test_the_same_name_is_fine_in_another_store(engine):
    repo = _repo(engine)
    repo.create(_zone(name="라운지"))
    other = repo.create(_zone(store_id=OTHER_STORE_ID, name="라운지"))
    assert other.store_id == OTHER_STORE_ID


# ---------------------------------------------------------------------------- #
# U                                                                              #
# ---------------------------------------------------------------------------- #


def test_update_renames_and_moves_the_clock(engine):
    repo = _repo(engine)
    created = repo.create(_zone(name="라운지"))
    later = datetime(2026, 5, 6, 7, 8, 9, tzinfo=timezone.utc)

    renamed = repo.update(
        store_id=STORE_ID,
        zone_id=created.id,
        mutate=lambda zone: zone.rename("컴퓨터존", now=later),
    )
    assert renamed.name == "컴퓨터존"
    assert renamed.updated_at == later
    # 통짜 UPDATE 라 `created_at` 도 `.values()` 에 들어간다 — 되쓰되 값은 안 움직인다.
    assert renamed.created_at == _CREATED


def test_update_does_not_cross_the_store_boundary(engine):
    """경계 술어가 락 SELECT 안에 있다 — 0행이라 UPDATE 가 아예 안 나간다."""
    repo = _repo(engine)
    created = repo.create(_zone(name="라운지"))

    assert (
        repo.update(
            store_id=OTHER_STORE_ID,
            zone_id=created.id,
            mutate=lambda zone: zone.rename("탈취", now=datetime.now(timezone.utc)),
        )
        is None
    )
    assert repo.find(store_id=STORE_ID, zone_id=created.id).name == "라운지"


def test_update_rolls_back_when_the_callback_raises(engine):
    """콜백이 터지면 UPDATE 가 발행되지 않고 트랜잭션이 되감긴다."""
    repo = _repo(engine)
    created = repo.create(_zone(name="라운지"))

    def _boom(zone: Zone) -> None:
        zone.rename("바뀐 이름", now=datetime.now(timezone.utc))
        raise RuntimeError("콜백 실패")

    with pytest.raises(RuntimeError):
        repo.update(store_id=STORE_ID, zone_id=created.id, mutate=_boom)

    assert repo.find(store_id=STORE_ID, zone_id=created.id).name == "라운지"


# ---------------------------------------------------------------------------- #
# 배정 — `aircons` 정본을 지난다                                                  #
# ---------------------------------------------------------------------------- #


def test_assignment_lands_in_zone_id_and_moves_between_zones(engine):
    """배정이 `aircons.zone_id` 한 칸에 남는다. 1:N 이라 두 존에 동시에 못 속한다."""
    repo = _repo(engine)
    lounge = repo.create(_zone(name="라운지"))
    computer = repo.create(_zone(name="컴퓨터존"))

    assert _attach(engine, AIRCON_1, lounge.id).zone_id == lounge.id
    assert _zone_id_of(engine, AIRCON_1) == lounge.id

    # 붙이는 한 문장이 곧 이동이다 — 앞 존에서 떼는 문장이 따로 없다.
    assert _attach(engine, AIRCON_1, computer.id).zone_id == computer.id
    assert _zone_id_of(engine, AIRCON_1) == computer.id


def test_detaching_clears_zone_id(engine):
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    _attach(engine, AIRCON_1, zone.id)

    aircon_repo = PostgresAirconRepository(sessionmaker(engine))
    detached = aircon_repo.update(
        store_id=STORE_ID, aircon_id=AIRCON_1, mutate=lambda aircon: aircon.leave_zone()
    )

    assert detached.zone_id is None
    assert _zone_id_of(engine, AIRCON_1) is None


def test_assignment_does_not_move_the_aircon_clock(engine):
    """배정이 바뀐 것은 그 에어컨의 프로필이 바뀐 것이 아니다 — `updated_at` 이 안 움직인다.

    통짜 UPDATE 가 `updated_at` 을 함께 쓰므로 전이가 그 값을 건드리면 여기서 드러난다
    (clock 규약 §4 (c) — 같은 컬럼이 두 시계로 갈리는 것을 막는 자리).
    """
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    with engine.connect() as conn:
        before = conn.execute(
            text("select updated_at from aircons where id = :id"), {"id": str(AIRCON_1)}
        ).scalar_one()

    _attach(engine, AIRCON_1, zone.id)

    with engine.connect() as conn:
        after = conn.execute(
            text("select updated_at from aircons where id = :id"), {"id": str(AIRCON_1)}
        ).scalar_one()
    assert after == before


def test_a_foreign_aircon_is_rejected_before_any_write(engine):
    """**저장 전 거절이다.** 잠그는 SELECT 의 매장 술어가 0행이라 UPDATE 가 안 나간다.

    전신은 존 저장소의 전량 교체 슬롯이었고, 그것은 커밋한 뒤 차집합으로 거절을 만들어
    **4xx 와 함께 배정이 남았다.** 여기서 재는 것은 그 자리가 닫혔다는 사실이다 — 거절
    뒤에도 남의 매장 에어컨의 `zone_id` 는 그대로 비어 있다.
    """
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))

    with pytest.raises(AppException) as raised:
        _attach(engine, AIRCON_OTHER, zone.id)

    assert raised.value.error_code is DeviceErrorCode.AIRCON_NOT_FOUND
    assert _zone_id_of(engine, AIRCON_OTHER) is None


# ---------------------------------------------------------------------------- #
# D                                                                              #
# ---------------------------------------------------------------------------- #


def test_delete_releases_the_assignment_first(engine):
    """`fk_aircons_zone_id_zones` 는 NO ACTION 이다 — 안 풀면 여기가 IntegrityError 다."""
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    _attach(engine, AIRCON_1, zone.id)
    _attach(engine, AIRCON_2, zone.id)

    assert repo.delete(store_id=STORE_ID, zone_id=zone.id) is True
    assert repo.find(store_id=STORE_ID, zone_id=zone.id) is None
    # 에어컨 행은 남는다 — 존이 사라져도 장비는 매장에 있다.
    assert _zone_id_of(engine, AIRCON_1) is None
    assert _zone_id_of(engine, AIRCON_2) is None


def _record_feedback(engine, zone_id: UUID | None) -> UUID:
    """그 존에 매달린 피드백 한 줄을 심고 id 를 돌려준다(어댑터를 안 거친다)."""
    feedback_id = uuid7()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into comfort_feedback (id, store_id, member_id, zone_id, feedback_type)
                values (:id, :store_id, :member_id, :zone_id, 'STEP_DOWN')
                """
            ),
            {
                "id": str(feedback_id),
                "store_id": str(STORE_ID),
                "member_id": str(MEMBER_ID),
                "zone_id": str(zone_id) if zone_id else None,
            },
        )
    return feedback_id


def _feedback_zone_of(engine, feedback_id: UUID):
    with engine.connect() as conn:
        return conn.execute(
            text("select zone_id from comfort_feedback where id = :id"), {"id": str(feedback_id)}
        ).scalar()


def test_delete_releases_the_feedback_attribution_and_keeps_the_row(engine):
    """`fk_comfort_feedback_zone_id_zones` 도 NO ACTION 이다 — 안 풀면 여기가 IntegrityError 다.

    그리고 푸는 방식이 **삭제가 아니라 해제**여야 한다. 손님이 실제로 낸 반응을 관리자의
    존 정리가 지워 버리면 원장에 구멍이 나고, 매장 축으로 읽는 두 경로(자동제어 중지 창
    판정 · 최근 이벤트 피드)가 조용히 짧아진다. 매장 귀속은 `store_id` 가 계속 진다.
    """
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    attached = _record_feedback(engine, zone.id)
    unattached = _record_feedback(engine, None)

    assert repo.delete(store_id=STORE_ID, zone_id=zone.id) is True

    assert _feedback_zone_of(engine, attached) is None  # 귀속만 풀렸다
    assert _feedback_zone_of(engine, unattached) is None  # 원래 없던 것은 그대로
    with engine.connect() as conn:
        surviving = conn.execute(
            text("select count(*) from comfort_feedback where store_id = :id"),
            {"id": str(STORE_ID)},
        ).scalar_one()
    assert surviving == 2  # 행은 둘 다 남는다 — 지우지 않는다


def _seed_sensor_node(engine) -> None:
    """이 매장 허브에 붙은 센서 노드 한 벌을 심는다 — 리딩이 가리킬 노드다."""
    with engine.begin() as conn:
        seed_devices(conn, (HUB_MAC, "HUB"), (NODE_MAC, "SENSOR_NODE"))
        conn.execute(
            text(
                """
                insert into hubs (id, store_id, name, mac_address, firmware_version, status)
                values (:id, :store_id, '존 IT 허브', :mac, '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(HUB_ID), "store_id": str(STORE_ID), "mac": HUB_MAC},
        )
        conn.execute(
            text(
                """
                insert into nodes (id, aircon_id, hub_id, mac_address, node_type, firmware_version, status)
                values (:id, null, :hub_id, :mac, 'SENSOR_NODE', '1.0.0', 'ONLINE')
                """
            ),
            {"id": str(NODE_ID), "hub_id": str(HUB_ID), "mac": NODE_MAC},
        )


def _record_reading(engine, zone_id: UUID | None) -> UUID:
    """그 존에 매달린 센서 리딩 한 줄을 심고 id 를 돌려준다(어댑터를 안 거친다)."""
    reading_id = uuid7()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into sensor_readings (id, node_id, zone_id, temperature, measured_at)
                values (:id, :node_id, :zone_id, 24.5, now())
                """
            ),
            {"id": str(reading_id), "node_id": str(NODE_ID), "zone_id": str(zone_id) if zone_id else None},
        )
    return reading_id


def _reading_zone_of(engine, reading_id: UUID):
    with engine.connect() as conn:
        return conn.execute(
            text("select zone_id from sensor_readings where id = :id"), {"id": str(reading_id)}
        ).scalar()


def test_delete_releases_the_sensor_reading_attribution_and_keeps_the_row(engine):
    """`fk_sensor_readings_zone_id_zones` 도 NO ACTION 이다 — 안 풀면 여기가 IntegrityError 다.

    그리고 푸는 방식이 **삭제가 아니라 해제**여야 한다. 리딩은 측정 원본이라 지우면 되찾을
    수 없고, 존이 풀려도 `node_id` 가 남아 노드 축으로 계속 읽힌다. 형제 존의 리딩은
    그대로 남아야 한다 — 술어가 잠근 존 하나로 좁혀져 있다는 뜻이다.
    """
    repo = _repo(engine)
    doomed = repo.create(_zone(name="라운지"))
    sibling = repo.create(_zone(name="홀"))
    _seed_sensor_node(engine)
    attached = _record_reading(engine, doomed.id)
    elsewhere = _record_reading(engine, sibling.id)

    assert repo.delete(store_id=STORE_ID, zone_id=doomed.id) is True

    assert _reading_zone_of(engine, attached) is None  # 귀속만 풀렸다
    assert _reading_zone_of(engine, elsewhere) == sibling.id  # 형제 존 것은 그대로
    assert _count(engine, "sensor_readings", "node_id = :id", {"id": str(NODE_ID)}) == 2


def _seed_schedule(engine, zone_id: UUID) -> None:
    """전환점 두 개를 심는다 — 존 삭제가 CASCADE 로 함께 지워야 하는 행들."""
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into zone_schedules (zone_id, iso_weekday, at, setpoint_c, kind)
                values (:zone_id, 1, '07:00', 23, 'SETPOINT'), (:zone_id, 1, '20:00', null, 'OFF')
                """
            ),
            {"zone_id": str(zone_id)},
        )


def _seed_operation_mode(engine, zone_id: UUID) -> UUID:
    """모드 지시 한 줄을 심고 id 를 돌려준다(어댑터를 안 거친다)."""
    mode_id = uuid7()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into zone_operation_modes (id, zone_id, mode, effective_at)
                values (:id, :zone_id, 'MANUAL', now())
                """
            ),
            {"id": str(mode_id), "zone_id": str(zone_id)},
        )
    return mode_id


def _seed_schedule_change(engine, zone_id: UUID) -> UUID:
    """시간표 변경 이력 한 줄을 심고 id 를 돌려준다(어댑터를 안 거친다).

    NOTE 좌표가 전·후 두 벌이라 `UPDATED` 는 **두 벌이 같은** 모양이다 — 여기서 재는 것은
    존 삭제가 이 행의 귀속을 어떻게 다루느냐이므로 어휘는 가장 단순한 값 변경으로 둔다.
    """
    change_id = uuid7()
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into zone_schedule_changes
                    (id, group_id, store_id, zone_id,
                     before_iso_weekday, before_at, after_iso_weekday, after_at,
                     kind, before_c, after_c, cause)
                values (:id, :group_id, :store_id, :zone_id,
                        1, '07:00', 1, '07:00',
                        'UPDATED', 23, 24, 'OPERATOR')
                """
            ),
            {
                "id": str(change_id),
                "group_id": str(uuid7()),
                "store_id": str(STORE_ID),
                "zone_id": str(zone_id),
            },
        )
    return change_id


def _count(engine, table: str, where: str, params: dict) -> int:
    with engine.connect() as conn:
        return conn.execute(text(f"select count(*) from {table} where {where}"), params).scalar_one()


def test_delete_lets_the_database_cascade_the_schedule(engine):
    """`fk_zone_schedules_zone_id_zones` 만 CASCADE 다 — 슬롯에 문장이 없어도 사라져야 한다.

    문장이 없다는 사실은 단위 래칫이 재지만, **CASCADE 가 실제로 걸려 있느냐**는 스키마만
    안다. 안 걸려 있으면 여기가 IntegrityError 로 빨개진다.
    """
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    _seed_schedule(engine, zone.id)
    assert _count(engine, "zone_schedules", "zone_id = :id", {"id": str(zone.id)}) == 2

    assert repo.delete(store_id=STORE_ID, zone_id=zone.id) is True

    assert _count(engine, "zone_schedules", "zone_id = :id", {"id": str(zone.id)}) == 0


def test_delete_removes_the_operation_mode_rows(engine):
    """모드 지시는 **행째** 사라진다 — 이 표엔 `store_id` 가 없어 귀속을 풀 축이 없다.

    비워 두면 어느 매장 것인지도 말 못 하는 행이 남고, 읽는 술어가 전부 `zone_id` 로
    시작해 아무도 못 읽는다. 형제 존의 지시는 그대로 남아야 한다 — 술어가 잠근 존 하나로
    좁혀져 있다는 뜻이다.
    """
    repo = _repo(engine)
    doomed = repo.create(_zone(name="라운지"))
    sibling = repo.create(_zone(name="홀"))
    _seed_operation_mode(engine, doomed.id)
    _seed_operation_mode(engine, doomed.id)
    surviving = _seed_operation_mode(engine, sibling.id)

    assert repo.delete(store_id=STORE_ID, zone_id=doomed.id) is True

    assert _count(engine, "zone_operation_modes", "zone_id = :id", {"id": str(doomed.id)}) == 0
    assert _count(engine, "zone_operation_modes", "id = :id", {"id": str(surviving)}) == 1


def test_delete_releases_the_schedule_change_attribution_and_keeps_the_row(engine):
    """`fk_zone_schedule_changes_zone_id_zones` 도 NO ACTION 이다 — 안 풀면 IntegrityError.

    그리고 푸는 방식이 **삭제가 아니라 해제**여야 한다(`comfort_feedback` 과 같은 패턴).
    시간표가 왜 그렇게 됐는지를 읽는 추적 창구는 매장 축이고, 매장 귀속은 `store_id` 가
    계속 진다 — 존을 정리했다고 그 내력이 사라지면 목록이 조용히 짧아진다.
    """
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    change_id = _seed_schedule_change(engine, zone.id)

    assert repo.delete(store_id=STORE_ID, zone_id=zone.id) is True

    with engine.connect() as conn:
        row = conn.execute(
            text("select zone_id, store_id from zone_schedule_changes where id = :id"),
            {"id": str(change_id)},
        ).one()
    assert row.zone_id is None  # 귀속만 풀렸다
    assert row.store_id == STORE_ID  # 매장은 계속 진다 — 행이 미아가 아니다


def test_a_foreign_delete_touches_none_of_the_zone_axis_tables(engine):
    """남의 매장에서 부른 삭제는 잎도 안 건드린다 — 해제 문장이 전부 락 뒤에 있다.

    모드 삭제 문장에는 매장 술어가 없다(그 표에 `store_id` 가 없다). 그 문장이 락보다
    앞서면 **남의 매장 존의 모드가 먼저 지워진 뒤에야 거절**하는 경로가 열린다.
    """
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    _seed_schedule(engine, zone.id)
    _seed_operation_mode(engine, zone.id)
    change_id = _seed_schedule_change(engine, zone.id)
    _seed_sensor_node(engine)
    reading_id = _record_reading(engine, zone.id)

    assert repo.delete(store_id=OTHER_STORE_ID, zone_id=zone.id) is False

    assert _count(engine, "zone_schedules", "zone_id = :id", {"id": str(zone.id)}) == 2
    assert _count(engine, "zone_operation_modes", "zone_id = :id", {"id": str(zone.id)}) == 1
    assert (
        _count(
            engine,
            "zone_schedule_changes",
            "id = :id and zone_id = :zid",
            {"id": str(change_id), "zid": str(zone.id)},
        )
        == 1
    )
    # 리딩 해제에도 매장 술어가 없다(그 표에 `store_id` 가 없다) — 락 뒤에 있어야 남는다.
    assert _reading_zone_of(engine, reading_id) == zone.id


def test_delete_does_not_cross_the_store_boundary(engine):
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    _attach(engine, AIRCON_1, zone.id)

    assert repo.delete(store_id=OTHER_STORE_ID, zone_id=zone.id) is False
    assert repo.find(store_id=STORE_ID, zone_id=zone.id) is not None
    # 남의 매장에서 부른 삭제가 배정을 건드리지 않았다 — 해제 UPDATE 가 락 뒤에 있다.
    assert _zone_id_of(engine, AIRCON_1) == zone.id


def test_delete_reports_absence_instead_of_raising(engine):
    repo = _repo(engine)
    assert repo.delete(store_id=STORE_ID, zone_id=UUID("019701ce-0000-7000-8000-0000000000ff")) is False


# ---------------------------------------------------------------------------- #
# 조회 투영 (존 + 배정 에어컨)                                                    #
# ---------------------------------------------------------------------------- #


def test_queries_join_zones_with_their_aircons(engine):
    repo = _repo(engine)
    queries = _queries(engine)
    lounge = repo.create(_zone(name="라운지"))
    empty = repo.create(_zone(name="컴퓨터존"))
    _attach(engine, AIRCON_1, lounge.id)
    _attach(engine, AIRCON_2, lounge.id)

    views = queries.find_zones_with_aircons(STORE_ID)
    assert [view.zone.id for view in views] == [lounge.id, empty.id]
    assert sorted(aircon.id for aircon in views[0].aircons) == sorted([AIRCON_1, AIRCON_2])
    # 빈 존이 정상 상태다 — 조인이 그 행을 떨어뜨리면 안 된다(LEFT 조인이 아니라 두 질의).
    assert views[1].aircons == []


def test_queries_find_one_and_respect_the_boundary(engine):
    repo = _repo(engine)
    queries = _queries(engine)
    zone = repo.create(_zone(name="라운지"))
    _attach(engine, AIRCON_1, zone.id)

    view = queries.find_zone_with_aircons(STORE_ID, zone.id)
    assert view.zone.id == zone.id
    assert [aircon.id for aircon in view.aircons] == [AIRCON_1]

    assert queries.find_zone_with_aircons(OTHER_STORE_ID, zone.id) is None


def test_queries_return_empty_for_a_store_with_no_zones(engine):
    """매장이 비어도 예외가 아니다 — 조회는 존재판정을 안 한다."""
    assert _queries(engine).find_zones_with_aircons(OTHER_STORE_ID) == []
