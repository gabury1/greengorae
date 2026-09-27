"""매장 저장소·조회 어댑터 실 DB 통합 테스트.

가짜 세션 단위 테스트는 SQL 문자열만 보므로 실제 컬럼/타입 불일치를 잡지 못한다.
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
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
    PostgresStoreRepository,
)
from app.core.domain.models.store.values.business_hours import BusinessHours
from app.core.domain.models.store.values.schedule import StoreSchedule

from tests.integration.conftest import make_integration_engine


from tests.integration.conftest import DB_URL

STORE_ID = UUID("019700ff-0000-7000-8000-0000000000e1")
LIVE_OWNER_ID = UUID("019700ff-0000-7000-8000-0000000000e2")
SUSPENDED_OWNER_ID = UUID("019700ff-0000-7000-8000-0000000000e3")
_NOW = datetime(2026, 8, 1, 3, 0, tzinfo=timezone.utc)
# 앱 표기 그대로의 영업시간 — 쉬는 요일은 키를 남기고 값만 null, 예외는 값이 있는 칸만.
_BUSINESS_HOURS = {
    "weekly": {
        **{day: {"open": "09:00", "close": "22:00"} for day in ("tue", "wed", "thu", "fri", "sat")},
        "mon": None,
        "sun": {"open": "10:00", "close": "24:00"},
    },
    "overrides": [
        {"date": "2026-09-24", "closed": True, "reason": "holiday"},
        {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
    ],
}


@pytest.fixture()
def engine():
    engine = make_integration_engine(DB_URL)
    _cleanup(engine)
    with engine.begin() as conn:
        conn.execute(
            text(
                """
                insert into stores (id, name, address, region, store_type, status)
                values (:id, '매장저장소 테스트 매장', '주소', '지역', 'CAFE', 'ACTIVE')
                """
            ),
            {"id": str(STORE_ID)},
        )
    yield engine
    _cleanup(engine)
    engine.dispose()


def _cleanup(engine) -> None:
    member_ids = [str(LIVE_OWNER_ID), str(SUSPENDED_OWNER_ID)]
    with engine.begin() as conn:
        conn.execute(text("delete from memberships where store_id = :id"), {"id": str(STORE_ID)})
        conn.execute(text("delete from members where id = any(:ids)"), {"ids": member_ids})
        conn.execute(text("delete from stores where id = :id"), {"id": str(STORE_ID)})


def _seed_owner(conn, member_id: UUID, *, member_status: str) -> None:
    conn.execute(
        text(
            """
            insert into members (id, name, oauth_provider, oauth_subject, status)
            values (:id, :name, 'google', :subject, :status)
            """
        ),
        {
            "id": str(member_id),
            "name": f"owner-{member_status}",
            "subject": f"store-repo:{member_id}",
            "status": member_status,
        },
    )
    conn.execute(
        text(
            """
            insert into memberships (id, member_id, store_id, store_role, status)
            values (:id, :member_id, :store_id, 'owner', 'active')
            """
        ),
        {"id": str(uuid4()), "member_id": str(member_id), "store_id": str(STORE_ID)},
    )


def test_owner_list_excludes_members_who_are_not_usable(engine):
    """정지된 회원은 owner 목록에 뜨지 않는다.

    소속(membership)만 active 인지 보면, 정지·탈퇴한 회원이 화면에는 owner 로 뜨는데
    "마지막 owner 를 지울 수 없다" 방어(`membership_helpers._fetch_has_last_owner_conflict`)는
    같은 사람을 owner 로 세지 않는다 — 화면엔 있는데 시스템은 없다고 보는 상태가 된다.
    두 판정이 같은 조건을 봐야 한다.
    """
    with engine.begin() as conn:
        _seed_owner(conn, LIVE_OWNER_ID, member_status="active")
        _seed_owner(conn, SUSPENDED_OWNER_ID, member_status="suspended")

    queries = PostgresStoreQueries(sessionmaker(engine))
    detail = queries.get_store_detail(str(STORE_ID))

    assert detail is not None
    owner_ids = {owner.member_id for owner in detail.owners}
    assert str(LIVE_OWNER_ID) in owner_ids
    assert str(SUSPENDED_OWNER_ID) not in owner_ids


def test_exists_true_for_seeded_store(engine):
    """존재 판정은 **조회 갈래**다(구 `StoreRepository.store_exists`).

    `find(id) -> Store | None` 로 대체되면 안 된다 — 호출자 셋(에어컨 등록·허브 등록·
    작업서 생성)의 목적이 "FK 위반 500 대신 404" 하나뿐이라, 엔티티 재구성이 끼는 순간
    그 셋이 재구성 실패라는 새 실패 모드를 물려받는다. 실 DB 로 재는 이유는 `id` 가
    uuid 컬럼이라 파이썬 `UUID` 가 그대로 실리는지가 여기서만 드러나기 때문이다.
    """
    queries = PostgresStoreQueries(sessionmaker(engine))

    assert queries.exists(STORE_ID) is True


def test_exists_false_for_unknown_id(engine):
    queries = PostgresStoreQueries(sessionmaker(engine))

    assert queries.exists(uuid4()) is False


# ---------------------------------------------------------------------------
# U 슬롯의 **엄격한 복원** — 04 §I 의 핵심 판정
# ---------------------------------------------------------------------------


def _poison_schedule(engine, raw: str) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("update stores set schedule = cast(:raw as jsonb) where id = :id"),
            {"raw": raw, "id": str(STORE_ID)},
        )


def _stored_schedule(engine):
    with engine.connect() as conn:
        return conn.execute(
            text("select schedule from stores where id = :id"), {"id": str(STORE_ID)}
        ).scalar_one()


def test_update_raises_on_a_broken_schedule_instead_of_overwriting_it(engine):
    """깨진 `schedule` JSONB 는 **예외로 올라간다** — 조용히 빈 값으로 덮지 않는다.

    조회 경로(`StoreQueries.get_schedule`)는 같은 입력을 빈 `StoreSchedule()` 로 강하한다.
    그 관용이 U 에 있으면 **읽기 전용 관용이 쓰기 파괴가 된다**: 통짜 UPDATE 라, 사장님이
    영업시간을 한 번 저장하는 순간 관리자가 넣은 제어 스케줄이 빈 값으로 영구 저장된다.

    여기서 재는 것은 두 가지다 — (1) 올라가는가, (2) **저장값이 안 다쳤는가.**
    (2)가 없으면 "예외는 나는데 그 전에 이미 덮었다"를 못 잡는다.
    """
    repo = PostgresStoreRepository(sessionmaker(engine))
    poison = '{"operating": "이건 dict 가 아니다"}'
    _poison_schedule(engine, poison)

    # 2026-08-05 부터 **타입 있는 에러**다 — 전에는 번역 없는 pydantic ValidationError 라
    # HTTP 500 으로 나갔다. 관용으로 바뀐 게 아니라 막힌 이유가 읽히게 된 것이다(08 D2).
    with pytest.raises(AppException) as exc:
        repo.update(
            STORE_ID,
            lambda store: store.change_business_hours(
                BusinessHours.model_validate(_BUSINESS_HOURS), now=_NOW
            ),
        )
    assert exc.value.error_code is StoreErrorCode.STORE_SCHEDULE_CORRUPTED

    # 깨진 값이 그대로 남아 있어야 한다 — 빈 스켈레톤으로 바뀌었으면 파괴가 일어난 것이다.
    assert _stored_schedule(engine) == {"operating": "이건 dict 가 아니다"}


def test_get_schedule_is_lenient_on_the_same_broken_row(engine):
    """같은 깨진 행을 **조회**는 빈 값으로 강하한다 — 두 갈래가 정말 갈렸는지의 짝 검증.

    위 테스트의 docstring 이 "조회는 관용" 이라고 주장하는데, 주장만 두면 다음 사람이
    관용을 U 쪽으로 옮겨도 아무도 안 빨개진다. 같은 입력에 대해 두 갈래가 **다르게**
    행동한다는 사실을 여기서 잰다. 저장값은 여전히 안 다친다(읽기라서).
    """
    queries = PostgresStoreQueries(sessionmaker(engine))
    _poison_schedule(engine, '{"operating": "이건 dict 가 아니다"}')

    schedule = queries.get_schedule(str(STORE_ID))

    assert schedule is not None
    assert schedule == StoreSchedule()
    assert _stored_schedule(engine) == {"operating": "이건 dict 가 아니다"}


def test_update_writes_when_the_schedule_is_intact(engine):
    """엄격한 복원이 **정상 경로를 막지 않는다**는 짝 검증.

    위 테스트만 있으면 "항상 터진다"도 통과한다. 성공하는 자리를 함께 재야
    엄격함이 기능이지 고장이 아니라는 것이 성립한다.
    """
    repo = PostgresStoreRepository(sessionmaker(engine))
    business_hours = _BUSINESS_HOURS

    updated = repo.update(
        STORE_ID,
        lambda store: store.change_business_hours(BusinessHours.model_validate(business_hours), now=_NOW),
    )

    assert updated.business_hours == BusinessHours.model_validate(business_hours)
    # RETURNING 만 보면 커밋 누락을 못 잡는다 — 별도 연결로 되읽는다.
    with engine.connect() as conn:
        stored = conn.execute(
            text("select business_hours from stores where id = :id"), {"id": str(STORE_ID)}
        ).scalar_one()
    assert stored == business_hours


def test_update_raises_on_a_broken_business_hours_instead_of_overwriting_it(engine):
    """깨진 `business_hours` JSONB 도 `schedule` 과 같은 코드로 막힌다 — 조용히 덮지 않는다.

    `business_hours` 가 값객체로 복원되므로 요일 키가 없는 `{}` 같은 옛 모양은 읽히지
    않는다. 여기서 재는 것은 (1) 타입 있는 409 로 올라가는가, (2) 저장값이 안 다쳤는가.
    """
    repo = PostgresStoreRepository(sessionmaker(engine))
    with engine.begin() as conn:
        conn.execute(
            text("update stores set business_hours = cast('{}' as jsonb) where id = :id"),
            {"id": str(STORE_ID)},
        )

    with pytest.raises(AppException) as exc:
        repo.update(STORE_ID, lambda store: store.change_schedule(StoreSchedule(), now=_NOW))
    assert exc.value.error_code is StoreErrorCode.STORE_SCHEDULE_CORRUPTED

    with engine.connect() as conn:
        stored = conn.execute(
            text("select business_hours from stores where id = :id"), {"id": str(STORE_ID)}
        ).scalar_one()
    assert stored == {}


def _set_business_hours(engine, raw: str | None) -> None:
    with engine.begin() as conn:
        conn.execute(
            text("update stores set business_hours = cast(:raw as jsonb) where id = :id"),
            {"raw": raw, "id": str(STORE_ID)},
        )


def test_get_settings_restores_stored_business_hours_as_value_object(engine):
    """조회도 저장된 JSONB 를 `BusinessHours` 로 복원한다 — U 슬롯이 쓴 값을 그대로 되읽는다."""
    repo = PostgresStoreRepository(sessionmaker(engine))
    repo.update(
        STORE_ID,
        lambda store: store.change_business_hours(BusinessHours.model_validate(_BUSINESS_HOURS), now=_NOW),
    )

    settings = PostgresStoreQueries(sessionmaker(engine)).get_settings(str(STORE_ID))

    assert settings is not None
    assert settings.business_hours == BusinessHours.model_validate(_BUSINESS_HOURS)


def test_get_settings_keeps_null_business_hours_as_unset(engine):
    """SQL NULL 은 "설정 안 함"이다 — 막지 않고 None 으로 둔다(픽스처 행이 NULL 이다)."""
    settings = PostgresStoreQueries(sessionmaker(engine)).get_settings(str(STORE_ID))

    assert settings is not None
    assert settings.business_hours is None


def test_get_settings_blocks_a_broken_business_hours_like_the_update_slot(engine):
    """깨진 `business_hours` 를 조회도 정본 복원과 같은 409 로 막는다 — 빈 값으로 내리지 않는다.

    `schedule` 의 조회 관용(`get_schedule`)과 다르게 간다. 이 값은 휴무 판정의 재료라,
    빈 값으로 내리면 사장님 화면과 판정이 틀린 값을 아무 신호 없이 믿는다. 저장값은 안 다친다.
    """
    _set_business_hours(engine, '{"weekly": {"mon": {"open": "09:00", "close": "22:00"}}}')

    with pytest.raises(AppException) as exc:
        PostgresStoreQueries(sessionmaker(engine)).get_settings(str(STORE_ID))

    assert exc.value.error_code is StoreErrorCode.STORE_SCHEDULE_CORRUPTED
    with engine.connect() as conn:
        stored = conn.execute(
            text("select business_hours from stores where id = :id"), {"id": str(STORE_ID)}
        ).scalar_one()
    assert stored == {"weekly": {"mon": {"open": "09:00", "close": "22:00"}}}


def test_update_raises_store_not_found_for_an_unknown_id(engine):
    """부재는 `None` 반환이 아니라 **타입 있는 도메인 예외**다(정본 U 계약: `-> Store` 고정)."""
    repo = PostgresStoreRepository(sessionmaker(engine))

    with pytest.raises(AppException) as exc:
        repo.update(
            uuid4(),
            lambda store: store.change_business_hours(
                BusinessHours.model_validate(_BUSINESS_HOURS), now=_NOW
            ),
        )
    assert exc.value.error_code is StoreErrorCode.STORE_NOT_FOUND


def _business_hours_shape(engine, store_id: UUID) -> tuple[bool, str | None]:
    """`(SQL NULL 인가, JSONB 타입 이름)` — 파이썬으로 읽으면 둘이 구별되지 않는다.

    psycopg 는 JSONB `null` 리터럴도 파이썬 `None` 으로 돌려준다. 그래서 응답 계약도
    조회 테스트도 두 표현을 구별하지 못한다 — 갈림이 드러나는 곳은 SQL 쪽이다.
    """
    with engine.connect() as conn:
        return tuple(
            conn.execute(
                text(
                    "select business_hours is null, jsonb_typeof(business_hours) from stores where id = :id"
                ),
                {"id": str(store_id)},
            ).one()
        )


def test_update_keeps_unset_business_hours_as_sql_null(engine):
    """영업시간을 안 건드린 U 가 `business_hours` 를 **SQL NULL 그대로** 둔다.

    정본 U 는 통짜 UPDATE 라 손대지 않은 칸도 `.values()` 에 적는다(컬럼 드리프트 래칫이
    그것을 요구한다). 그래서 스케줄만 바꾼 요청 하나가 **이미 있던 행**의
    `business_hours` 표현을 바꿀 수 있는 자리가 됐다 — 파이썬 `None` 이 JSONB `null`
    리터럴로 나가면 `where business_hours is null` 이 그 매장을 더는 세지 않는다.
    포트 계약(`ports/contracts/store.py`)이 "None 은 영업시간 미설정" 을 값으로 못박고
    있고, 로드맵의 `business_hours ↔ stores.schedule.operating` 통일 마이그레이션이 바로
    그 술어로 대상을 고른다.

    NOTE 응답으로는 안 보인다 — psycopg 가 JSON null 을 `None` 으로 돌려줘 wire 스냅샷도
    조회 테스트도 그대로다. 그래서 여기서 SQL 로 잰다. 선언 쪽 정본은
    `tests/unit/test_orm_conventions.py` 의 `_NULLABLE_JSONB_NULL_SPELLING` 이다.
    """
    assert _business_hours_shape(engine, STORE_ID) == (True, None), "픽스처 행이 이미 NULL 이 아니다"
    repo = PostgresStoreRepository(sessionmaker(engine))

    updated = repo.update(STORE_ID, lambda store: store.change_schedule(StoreSchedule(), now=_NOW))

    assert updated.business_hours is None
    assert _business_hours_shape(engine, STORE_ID) == (True, None)
