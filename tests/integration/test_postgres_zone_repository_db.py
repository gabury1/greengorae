"""존(`zones`) 저장소·조회 실 DB 통합 테스트.

단위 계약 테스트(`tests/unit/test_zone_repository_contract.py`)는 세션 대역이라 SQL
문자열과 시그니처만 본다 — 컬럼 타입·제약·FK·락처럼 **DB 를 만나야 드러나는 것**이 그
그물 밖이다. 이 파일이 그 자리를 맡는다. 로컬 Postgres 가 떠 있을 때만 실행 — 없으면 skip.
가드 계약(스킵/실패 조건)은 `tests/integration/conftest.py` 한 곳에 있다.

이 테이블에서만 재야 하는 것이 넷이다.

- **이름 유니크가 부분(partial) 이다.** `(store_id, lower(name)) WHERE status='ACTIVE'` —
  대소문자가 접히고 **접은 존의 이름은 재사용된다.** 단위 테스트로는 원리상 안 보인다
  (그 술어를 아는 것은 DB 뿐이다).
- **삭제가 배정을 먼저 푼다.** `fk_aircons_zone_id_zones` 가 NO ACTION 이라, 안 풀면
  IntegrityError 로 번역 없는 500 이 된다.
- **배정 갱신이 원자다.** 해제와 배정이 한 트랜잭션이라 중간 상태가 커밋되지 않고,
  남의 매장 에어컨은 매장 술어에 안 걸려 그냥 안 붙는다.
- **매장 경계가 락 술어 안에 있다.** 타 매장 존을 대상으로 한 U/D 가 0행으로 끝난다.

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

from app.core.adapters.outbound.persistence.queries.postgres_zone_queries import PostgresZoneQueries
from app.core.adapters.outbound.persistence.repositories.postgres_zone_repository import (
    PostgresZoneRepository,
)
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.zone import Zone

from tests.integration.conftest import DB_URL, make_integration_engine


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

# 앱 시계가 실제로 저장되는지 보려면 **DB 시계와 확실히 다른 값**이어야 한다.
# `server_default now()` 가 메운 값과 우연히 같아 보이는 일이 없게 과거로 못박는다.
_CREATED = datetime(2026, 1, 2, 3, 4, 5, tzinfo=timezone.utc)


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL, required_tables={"zones": "20260814_0001_add_zones"})
    _cleanup(engine)
    _seed(engine)
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    with engine.begin() as conn:
        # 자식 → 부모 순서다(FK 방향이 그렇다). 앞선 실패가 남긴 잔재 위에서도 픽스처가
        # 서야 하므로 존재 여부를 안 묻고 지운다.
        conn.execute(
            text("delete from comfort_feedback where store_id = any(:ids)"),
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

    번역이 없으므로 `IntegrityError` 가 그대로 올라온다 — 존 전용 에러코드가 서면
    (창구 슬라이스) 이 단언이 그 코드로 바뀐다(포트 docstring).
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
# 배정 갱신 (원자)                                                                #
# ---------------------------------------------------------------------------- #


def test_replace_aircons_attaches_and_detaches_in_one_transaction(engine):
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))

    assert sorted(
        repo.replace_aircons(store_id=STORE_ID, zone_id=zone.id, aircon_ids=[AIRCON_1, AIRCON_2])
    ) == sorted([AIRCON_1, AIRCON_2])
    assert _zone_id_of(engine, AIRCON_1) == zone.id
    assert _zone_id_of(engine, AIRCON_2) == zone.id

    # 목록에서 빠진 것은 떨어진다 — "더하기" 가 아니라 "통째 교체" 다.
    assert repo.replace_aircons(store_id=STORE_ID, zone_id=zone.id, aircon_ids=[AIRCON_2]) == [AIRCON_2]
    assert _zone_id_of(engine, AIRCON_1) is None
    assert _zone_id_of(engine, AIRCON_2) == zone.id


def test_an_empty_list_detaches_everything(engine):
    """빈 목록은 '전부 해제' 다 — `None`(존 없음)과 뜻이 다르다."""
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    repo.replace_aircons(store_id=STORE_ID, zone_id=zone.id, aircon_ids=[AIRCON_1])

    assert repo.replace_aircons(store_id=STORE_ID, zone_id=zone.id, aircon_ids=[]) == []
    assert _zone_id_of(engine, AIRCON_1) is None


def test_a_foreign_aircon_is_not_attached_and_shows_up_as_a_gap(engine):
    """남의 매장 에어컨은 매장 술어에 안 걸려 그냥 안 붙는다 — 예외가 아니다.

    창구가 400 을 만드는 재료는 요청과 반환값의 차집합이다(포트 docstring).
    """
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))

    attached = repo.replace_aircons(store_id=STORE_ID, zone_id=zone.id, aircon_ids=[AIRCON_1, AIRCON_OTHER])
    assert attached == [AIRCON_1]
    assert _zone_id_of(engine, AIRCON_OTHER) is None


def test_replace_aircons_does_not_cross_the_store_boundary(engine):
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    assert repo.replace_aircons(store_id=OTHER_STORE_ID, zone_id=zone.id, aircon_ids=[AIRCON_OTHER]) is None
    assert _zone_id_of(engine, AIRCON_OTHER) is None


# ---------------------------------------------------------------------------- #
# D                                                                              #
# ---------------------------------------------------------------------------- #


def test_delete_releases_the_assignment_first(engine):
    """`fk_aircons_zone_id_zones` 는 NO ACTION 이다 — 안 풀면 여기가 IntegrityError 다."""
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    repo.replace_aircons(store_id=STORE_ID, zone_id=zone.id, aircon_ids=[AIRCON_1, AIRCON_2])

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
                values (:id, :store_id, :member_id, :zone_id, 'TOO_HOT')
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


def test_delete_does_not_cross_the_store_boundary(engine):
    repo = _repo(engine)
    zone = repo.create(_zone(name="라운지"))
    repo.replace_aircons(store_id=STORE_ID, zone_id=zone.id, aircon_ids=[AIRCON_1])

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
    repo.replace_aircons(store_id=STORE_ID, zone_id=lounge.id, aircon_ids=[AIRCON_1, AIRCON_2])

    views = queries.find_zones_with_aircons(STORE_ID)
    assert [view.zone.id for view in views] == [lounge.id, empty.id]
    assert sorted(aircon.id for aircon in views[0].aircons) == sorted([AIRCON_1, AIRCON_2])
    # 빈 존이 정상 상태다 — 조인이 그 행을 떨어뜨리면 안 된다(LEFT 조인이 아니라 두 질의).
    assert views[1].aircons == []


def test_queries_find_one_and_respect_the_boundary(engine):
    repo = _repo(engine)
    queries = _queries(engine)
    zone = repo.create(_zone(name="라운지"))
    repo.replace_aircons(store_id=STORE_ID, zone_id=zone.id, aircon_ids=[AIRCON_1])

    view = queries.find_zone_with_aircons(STORE_ID, zone.id)
    assert view.zone.id == zone.id
    assert [aircon.id for aircon in view.aircons] == [AIRCON_1]

    assert queries.find_zone_with_aircons(OTHER_STORE_ID, zone.id) is None


def test_queries_return_empty_for_a_store_with_no_zones(engine):
    """매장이 비어도 예외가 아니다 — 조회는 존재판정을 안 한다."""
    assert _queries(engine).find_zones_with_aircons(OTHER_STORE_ID) == []
