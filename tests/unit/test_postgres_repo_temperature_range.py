"""매장 설정(온도범위·영업시간) 어댑터 — 세 갈래로 갈린 뒤의 SQL 계약.

2026-08-01 항목 7 전까지 아래 셋이 전부 `PostgresStoreRepository` 한 클래스에 있었다.
어디로 갔는지와 **그 근거**는 각 포트 docstring 에 있고, 여기서는 갈린 뒤에도 발행되는
SQL 이 그대로인지를 잰다(커밋 규율: 옮길 때 SQL 을 한 글자도 바꾸지 않는다):

    get_store_settings            → PostgresStoreQueries.get_settings              (조회)
    update_store_temperature_range→ PostgresControlPolicyRepository.retune         (원자)
    update_store_business_hours   → PostgresStoreRepository.update + change_business_hours (U)

세 번째만 모양이 바뀌었다 — U 슬롯이라 **락 SELECT → 복원 → mutate → 통짜 UPDATE** 다.
그래서 이 파일의 마지막 테스트는 "UPDATE 에 status 술어가 없다"에 더해 락 술어와
통짜 UPDATE 라는 새 성질도 함께 잰다.
"""

from __future__ import annotations

from datetime import datetime, timezone
import pytest
from decimal import Decimal
from typing import Any
from uuid import UUID

from sqlalchemy.dialects import postgresql

from app.common.error import AppException, StoreErrorCode
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.repositories.postgres_control_policy_repository import (
    PostgresControlPolicyRepository,
)
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries
from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
    PostgresStoreRepository,
)
from app.core.domain.models.store.store import Store
from app.core.domain.models.store.values.business_hours import BusinessHours

_STORE_ID = UUID("019700ff-0000-7000-8000-00000000c001")
_NOW = datetime(2026, 8, 1, 3, 0, tzinfo=timezone.utc)
# 앱 표기 그대로의 영업시간 — 저장되는 JSONB 가 이 dict 와 같아야 한다.
_BUSINESS_HOURS = {
    "weekly": {
        **{day: {"open": "09:00", "close": "22:00"} for day in ("mon", "tue", "wed", "thu", "fri")},
        "sat": None,
        "sun": None,
    },
    "overrides": [],
}


class FakeResult:
    def __init__(self, row: dict[str, Any] | None):
        self._row = row

    def mappings(self) -> "FakeResult":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._row

    def one_or_none(self) -> dict[str, Any] | None:
        return self._row


class FakeSession:
    def __init__(self, factory: "FakeSessionFactory"):
        self.factory = factory

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        self.factory.calls.append((str(statement), params or {}))
        # ORM 전환(raw text() → Core select()/update()) 후 리터럴 값·바인드파라미터
        # 이름은 execute()의 params 인자로 넘어오지 않고 statement 자체에 실린다.
        # 구조·바인드값 검증을 위해 statement 객체도 그대로 보관한다.
        self.factory.statements.append(statement)
        return FakeResult(self.factory.row)

    def commit(self) -> None:
        self.factory.commits += 1

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeSessionFactory:
    """sessionmaker 대역 — 모든 execute가 같은 row를 돌려주고 호출/커밋을 기록한다."""

    def __init__(self, row: dict[str, Any] | None):
        self.row = row
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.statements: list[Any] = []
        self.commits = 0

    def __call__(self) -> FakeSession:
        return FakeSession(self)


def build_queries(row: dict[str, Any] | None):
    session_factory = FakeSessionFactory(row)
    return (
        PostgresStoreQueries(
            session_factory,
            device_offline_threshold_seconds=90,
            hub_offline_threshold_seconds=90,
        ),
        session_factory,
    )


def build_policy_repo(row: dict[str, Any] | None):
    session_factory = FakeSessionFactory(row)
    return PostgresControlPolicyRepository(session_factory), session_factory


def build_store_repo(row: dict[str, Any] | None):
    session_factory = FakeSessionFactory(row)
    return PostgresStoreRepository(session_factory), session_factory


def _joined(session_factory: FakeSessionFactory) -> str:
    return "\n".join(sql.lower() for sql, _ in session_factory.calls)


def _pg_sql(statement) -> str:
    """Core statement를 postgresql 방언으로 컴파일한 SQL 문자열(소문자).

    ORM 전환 후 raw `text()`가 사라져 named bindparam(예: `:min_c`)이 컬럼명 기반의
    자동 생성 이름(`:min_target_temp`)으로 바뀐다. 방언 컴파일로 실제 발행 SQL 구조를
    검증한다 — 값 자체는 `_pg_params`로 확인한다.
    """
    return str(statement.compile(dialect=postgresql.dialect())).lower()


def _pg_params(statement) -> dict[str, Any]:
    """Core statement의 바인드 파라미터 딕셔너리(postgresql 컴파일 기준).

    자동 생성 파라미터 이름(`store_id_1`, `greatest_1` 등)은 SQLAlchemy 버전에 따라
    달라질 수 있어, 이름이 아니라 값(.values())으로 존재를 확인한다.
    """
    return dict(statement.compile(dialect=postgresql.dialect()).params)


def _store_row(**overrides: Any) -> dict[str, Any]:
    """잠긴 stores 행 대역 — 저장 컬럼 전부를 채운다(복원이 엄격하다)."""
    store = Store.register(name="카페 서늘", address="", store_type="CAFE", now=_NOW)
    row = {name: getattr(store, name) for name in StoreRow.__table__.columns.keys()}
    row["id"] = _STORE_ID
    row["schedule"] = {}
    row.update(overrides)
    return row


# ---------------------------------------------------------------------------
# 조회 갈래 — StoreQueries.get_settings
# ---------------------------------------------------------------------------


def test_get_settings_returns_temperature_range_from_active_policy():
    queries, session_factory = build_queries(
        {
            "business_hours": _BUSINESS_HOURS,
            "min_target_temp": Decimal("24.0"),
            "max_target_temp": Decimal("27.0"),
        },
    )

    settings = queries.get_settings("store-1")

    assert settings is not None
    assert settings.temperature_range.min_c == 24.0
    assert settings.temperature_range.max_c == 27.0
    joined = _joined(session_factory)
    assert "control_policies" in joined
    assert "min_target_temp" in joined
    assert "aircon_id is null" in joined
    # ORM 전환 후 status 필터는 리터럴이 아니라 bindparam(:status_1)으로 컴파일된다
    # (구 raw text()의 인라인 리터럴과 다름) — 방언 컴파일 SQL로 필터 존재를,
    # 바인드 값으로 'ACTIVE'가 실제 실렸는지를 확인한다.
    stmt = session_factory.statements[0]
    pg_sql = _pg_sql(stmt)
    assert "control_policies.status = " in pg_sql
    assert "ACTIVE" in _pg_params(stmt).values()


def test_get_settings_restores_stored_business_hours_as_value_object():
    """저장된 JSONB 는 `BusinessHours` 값객체로 복원된다 — 쓰기 경로와 같은 규칙을 통과한 값이다."""
    stored = {
        "weekly": _BUSINESS_HOURS["weekly"],
        "overrides": [
            {"date": "2026-09-25", "open": "12:00", "close": "18:00"},
            {"date": "2026-09-24", "closed": True, "reason": "holiday"},
        ],
    }
    queries, _ = build_queries({"business_hours": stored, "min_target_temp": None, "max_target_temp": None})

    settings = queries.get_settings("store-1")

    assert settings is not None
    assert isinstance(settings.business_hours, BusinessHours)
    assert settings.business_hours == BusinessHours.model_validate(stored)
    assert [o.date for o in settings.business_hours.overrides] == ["2026-09-24", "2026-09-25"]


def test_get_settings_restores_the_pilot_store_shape():
    """운영에 실재하는 저장 모양(파일럿 매장, 2026-09-28 실측)이 막히지 않고 그대로 읽힌다.

    이 행은 값객체 이전의 손검증 쓰기가 남긴 것이라 키 순서가 알파벳순이다(JSONB 가 정렬한다).
    """
    workday = {"open": "06:00", "close": "20:30"}
    stored = {
        "weekly": {
            "fri": workday,
            "mon": workday,
            "sat": {"open": "10:00", "close": "20:30"},
            "sun": None,
            "thu": workday,
            "tue": workday,
            "wed": workday,
        },
        "overrides": [],
    }
    queries, _ = build_queries({"business_hours": stored, "min_target_temp": None, "max_target_temp": None})

    settings = queries.get_settings("store-1")

    assert settings is not None
    assert settings.business_hours is not None
    assert settings.business_hours.weekly.sun is None
    assert settings.business_hours.weekly.mon == settings.business_hours.weekly.fri
    assert settings.business_hours.overrides == []


def test_get_settings_keeps_null_business_hours_as_unset():
    """SQL NULL 은 깨진 값이 아니라 "설정 안 함"이다 — 막지 않고 None 으로 둔다."""
    queries, _ = build_queries({"business_hours": None, "min_target_temp": None, "max_target_temp": None})

    settings = queries.get_settings("store-1")

    assert settings is not None
    assert settings.business_hours is None


@pytest.mark.parametrize(
    "stored",
    [
        pytest.param({}, id="빈-dict"),
        pytest.param({"weekly": None, "overrides": []}, id="weekly-가-null"),
        pytest.param({"weekly": "쓰레기"}, id="weekly-가-문자열"),
        pytest.param("dict-이-아님", id="컬럼이-비-dict"),
        pytest.param({"weekly": {"mon": {"open": "09:00", "close": "22:00"}}}, id="요일-하나"),
        pytest.param({"weekly": _BUSINESS_HOURS["weekly"], "overrides": None}, id="overrides-가-null"),
        pytest.param({"weekly": _BUSINESS_HOURS["weekly"], "overrides": 42}, id="overrides-가-순회-불가"),
        pytest.param(
            {"weekly": _BUSINESS_HOURS["weekly"], "overrides": [{"closed": True, "reason": "date 없음"}]},
            id="override-에-date-없음",
        ),
        pytest.param(
            {"weekly": {**_BUSINESS_HOURS["weekly"], "mon": {"open": "22:00", "close": "09:00"}}},
            id="open-이-close-뒤",
        ),
    ],
)
def test_get_settings_blocks_broken_business_hours(stored):
    """깨진 저장값은 빈 값으로 강하하지 않고 정본 복원과 같은 409 로 막는다.

    빈 값으로 내리면 사장님 화면에는 "영업시간 없음" 이 뜨고, 휴무 판정은 그 매장을
    영업일로 읽는다 — 틀린 값이 아무 신호 없이 퍼진다.
    """
    queries, _ = build_queries({"business_hours": stored, "min_target_temp": None, "max_target_temp": None})

    with pytest.raises(AppException) as exc_info:
        queries.get_settings("store-1")

    assert exc_info.value.error_code is StoreErrorCode.STORE_SCHEDULE_CORRUPTED


def test_get_settings_falls_back_to_business_hours_without_policy():
    # Store exists (row present) but no active control policy -> temp cols null.
    queries, _session_factory = build_queries(
        {
            "business_hours": _BUSINESS_HOURS,
            "min_target_temp": None,
            "max_target_temp": None,
        },
    )

    settings = queries.get_settings("store-1")

    assert settings is not None
    assert settings.temperature_range is None
    assert settings.business_hours == BusinessHours.model_validate(_BUSINESS_HOURS)


def test_get_settings_returns_none_when_store_missing():
    queries, _session_factory = build_queries(None)

    assert queries.get_settings("store-1") is None


# ---------------------------------------------------------------------------
# 원자 — ControlPolicyRepository.retune
# ---------------------------------------------------------------------------


def test_retune_updates_policy_with_default_clamp():
    repo, session_factory = build_policy_repo(
        {"min_target_temp": Decimal("24.0"), "max_target_temp": Decimal("27.0")},
    )

    result = repo.retune(store_id=_STORE_ID, min_temp=24.0, max_temp=27.0, now=_NOW)

    assert result is not None
    assert result.min_c == 24.0
    assert result.max_c == 27.0

    update_stmt = next(
        stmt for stmt in session_factory.statements if "update control_policies" in str(stmt).lower()
    )
    low = _pg_sql(update_stmt)
    # ORM 전환 후 바인드파라미터 이름·플레이스홀더 문법(postgresql=%(name)s)은 구 raw
    # text()의 :min_c/:max_c와 다르다 — SET 대상 컬럼과 클램프 수식 구조(greatest(min,
    # least(default, max)))는 방언 컴파일 SQL로, 실제 바인딩 값은 params로 확인한다.
    assert "set min_target_temp=" in low
    assert "max_target_temp=" in low
    assert "default_target_temp=greatest(" in low.replace(" ", "")
    assert "least(control_policies.default_target_temp," in low
    # 대상 술어 셋이 **UPDATE 의 WHERE 안**에 있다는 것이 이 원자의 축이다 — 술어가
    # 문장 밖으로 나가면(먼저 SELECT 해서 id 를 찾고 그 id 로 UPDATE) 그 사이에 정책이
    # 비활성화돼도 죽은 행에 쓰고 200 을 준다.
    assert "aircon_id is null" in low
    assert "control_policies.status = " in low
    # settings_update_events table was removed; must not be referenced anymore.
    assert "settings_update_events" not in low

    params = _pg_params(update_stmt)
    assert 24.0 in params.values()
    assert 27.0 in params.values()
    assert _STORE_ID in params.values()
    assert "ACTIVE" in params.values()
    # `updated_at` 은 **앱 시계**다(주입받은 `now`). DB 시계로 되돌아가면 여기가 빨개진다.
    assert _NOW in params.values()
    # 쓰기 경로는 명시 커밋으로 닫힌다 — 커밋이 빠지면 UPDATE가 롤백된다.
    assert session_factory.commits == 1


def test_retune_returns_none_when_policy_missing():
    repo, session_factory = build_policy_repo(None)

    assert repo.retune(store_id=_STORE_ID, min_temp=24.0, max_temp=27.0, now=_NOW) is None
    joined = _joined(session_factory)
    assert "update control_policies" in joined
    assert "insert into control_policies" not in joined


def test_retune_helper_blocks_nonfinite_preserves_finite():
    """쓰기 경로의 RETURNING 되읽기도 읽기다 — finite 는 보존, 비유한은 None.

    NOTE 이 헬퍼는 `PostgresStoreQueries._mobile_temperature_range_or_none` 의 **쌍둥이**다
    (독립성 계약이 파일 단위라 서로 import 할 수 없다). 조회 쪽 짝은
    tests/unit/test_postgres_repo_mobile.py 가 잰다 — 한쪽만 고치면 읽기와 쓰기의
    방어가 갈린다. 두 파일이 같은 성질을 각자 재는 이유가 그것이다.
    """
    helper = PostgresControlPolicyRepository._temperature_range_or_none
    assert helper(Decimal("10.0"), Decimal("40.0"), context="test").min_c == 10.0
    assert helper(Decimal("Infinity"), Decimal("27.0"), context="test") is None
    assert helper(Decimal("24.0"), Decimal("-Infinity"), context="test") is None
    assert helper(None, Decimal("27.0"), context="test") is None


# ---------------------------------------------------------------------------
# U — StoreRepository.update (영업시간 저장이 타는 자리)
# ---------------------------------------------------------------------------


def test_update_business_hours_does_not_filter_by_store_status():
    business_hours = _BUSINESS_HOURS
    repo, session_factory = build_store_repo(_store_row(business_hours=business_hours))

    updated = repo.update(
        _STORE_ID,
        lambda store: store.change_business_hours(BusinessHours.model_validate(business_hours), now=_NOW),
    )

    assert updated.business_hours == BusinessHours.model_validate(business_hours)

    update_stmt = next(stmt for stmt in session_factory.statements if "update stores" in str(stmt).lower())
    low = _pg_sql(update_stmt)
    # 매장 status 로 대상을 거르지 않는다 — 구 `update_store_business_hours` 의 계약이다.
    # (`status` 는 SET 절과 RETURNING 절에도 나온다. **WHERE 절만** 잘라서 본다.)
    where_clause = low.split(" where ", 1)[1].split(" returning ", 1)[0]
    assert "status" not in where_clause

    params = _pg_params(update_stmt)
    assert _STORE_ID in params.values()
    assert business_hours in params.values()
    assert session_factory.commits == 1


def test_update_locks_the_row_before_reading_it():
    """(1) 락 SELECT 가 `FOR UPDATE` 인지.

    통짜 UPDATE 라 락이 없으면 그 사이에 끼어든 다른 쓰기(work order 완료 시 stores
    상태 승격 등)가 **조용히 되감긴다**. 락은 이 슬롯의 성질이지 장식이 아니다.
    """
    repo, session_factory = build_store_repo(_store_row())

    repo.update(
        _STORE_ID,
        lambda store: store.change_business_hours(BusinessHours.model_validate(_BUSINESS_HOURS), now=_NOW),
    )

    lock_stmt = session_factory.statements[0]
    low = _pg_sql(lock_stmt)
    assert "for update" in low
    assert "from stores" in low
    assert _STORE_ID in _pg_params(lock_stmt).values()


def test_update_writes_every_stored_column_but_the_identifier():
    """(4) 통짜 UPDATE — SET 대상이 `id` 를 뺀 저장 컬럼 전부인지.

    여기서 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다. 같은 등식을
    `tests/unit/test_orm_conventions.py` 가 AST 로 잰다 — 여기는 실제 컴파일된 UPDATE 로
    한 번 더 잰다(그쪽은 `.values()` 키를 읽고, 여기는 발행 SQL 을 읽는다).
    """
    repo, session_factory = build_store_repo(_store_row())

    repo.update(
        _STORE_ID,
        lambda store: store.change_business_hours(BusinessHours.model_validate(_BUSINESS_HOURS), now=_NOW),
    )

    update_stmt = next(stmt for stmt in session_factory.statements if "update stores" in str(stmt).lower())
    set_clause = _pg_sql(update_stmt).split(" set ", 1)[1].split(" where ", 1)[0]
    expected = set(StoreRow.__table__.columns.keys()) - {"id"}
    missing = sorted(name for name in expected if f"{name}=" not in set_clause.replace(" ", ""))
    assert missing == [], f"통짜 UPDATE 에서 빠진 컬럼(갱신이 조용히 유실된다): {missing}"
    assert "id=" not in set_clause.replace(" ", "").replace("aircon_count=", "").replace("store_id=", ""), (
        "식별자는 WHERE 술어지 SET 대상이 아니다"
    )
