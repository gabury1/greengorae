"""정본 C `PostgresStoreRepository.create` — stores + 기본 control_policies 한 트랜잭션.

2026-08-01 항목 7 전까지 이 슬롯은 `create_store(name, store_type, address) -> str` 이었고
(2026-08-02 에 `provision` → `create` 로 개명됐다)
**엔티티를 아예 안 거쳤다** — `id=str(uuid7())` 발급과 `region=""` 이 어댑터의 SQL
리터럴이었다. 이제 그 셋의 정본은 `Store.register` 다. 그래서 이 파일이
재는 것도 둘로 갈린다:
  · 어댑터가 **엔티티가 준 값을 그대로 싣는지**(발급을 다시 하지 않는지).
  · 정책 INSERT 가 같은 세션·한 커밋 안에 있는지(정책 없는 매장이 남지 않는다).
"저 값이 왜 그 값인가"(빈 지역 등)는 엔티티 쪽 테스트가 잰다
(`tests/unit/test_store_entity.py` 의 `TestRegisterAsSubmitted`).
"""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.repositories.postgres_store_repository import (
    PostgresStoreRepository,
)
from app.common.error import AppException, StoreErrorCode
from app.core.domain.models.store.store import Store

_NOW = datetime(2026, 8, 1, 3, 0, tzinfo=timezone.utc)


class FakeResult:
    def __init__(self, row: dict[str, Any] | None):
        self._row = row

    def mappings(self) -> "FakeResult":
        return self

    def first(self) -> dict[str, Any] | None:
        return self._row


class FakeSession:
    def __init__(self, factory: "FakeSessionFactory"):
        self.factory = factory

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        self.factory.calls.append((str(statement), params or {}))
        # ORM 전환(raw text() → Core insert().values()) 후 리터럴 값은 execute()의
        # params 인자로 넘어오지 않고 statement 자체에 바인딩된다. 구조·바인드값
        # 검증을 위해 statement 객체도 그대로 보관한다(문자열만으로는 :id 같은
        # 플레이스홀더만 보이고 실제 값이 안 보인다).
        self.factory.statements.append(statement)
        return FakeResult(self.factory.returning_row)

    def commit(self) -> None:
        self.factory.commits += 1

    def __enter__(self) -> "FakeSession":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeSessionFactory:
    """sessionmaker 대역 — 실행된 statement/params와 커밋 횟수를 기록한다."""

    def __init__(self, returning_row: dict[str, Any] | None = None):
        self.returning_row = returning_row
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.statements: list[Any] = []
        self.commits = 0

    def __call__(self) -> FakeSession:
        return FakeSession(self)


def _row_for(store: Store) -> dict[str, Any]:
    """`RETURNING *` 이 돌려줄 stores 행 — 저장 컬럼 전부를 엔티티 값으로 채운다."""
    return {name: getattr(store, name) for name in StoreRow.__table__.columns.keys()}


def _new_store() -> Store:
    return Store.register(
        name="카페 서늘",
        store_type="CAFE",
        address="서울시 강남구",
        now=_NOW,
    )


def test_create_writes_the_store_and_its_default_control_policy_in_one_commit(monkeypatch):
    store = _new_store()
    session_factory = FakeSessionFactory(_row_for(store))
    policy_id = "019700ff-0000-7000-8000-00000000c002"
    # 어댑터에 남은 `uuid7()` 호출은 **정책 행 하나뿐**이다 — 매장 식별자는 엔티티가
    # 들고 온다. 하나만 흘려도 충분하다는 사실 자체가 그 계약을 잰다: 매장 쪽이 다시
    # `uuid7()` 를 부르면 `StopIteration` 으로 즉시 빨개진다.
    ids = iter([policy_id])
    monkeypatch.setattr(
        "app.core.adapters.outbound.persistence.repositories.postgres_store_repository.uuid7",
        lambda: next(ids),
    )

    result = PostgresStoreRepository(session_factory).create(store)

    # 반환은 입력 엔티티가 아니라 RETURNING 행으로 **재구성한** 매장이다
    # (`floor_area_m2` 가 numeric(10,2) 라 저장 시 반올림된 값이 응답 계약이다).
    assert result is not store
    assert result.id == store.id

    joined = "\n".join(sql.lower() for sql, _ in session_factory.calls)
    assert "insert into stores" in joined
    assert "insert into control_policies" in joined

    store_stmt, policy_stmt = session_factory.statements
    store_params = store_stmt.compile().params
    # 식별자·지역은 **엔티티가 정한다** — 어댑터가 다시 발급하거나 리터럴로 박지 않는다.
    assert store_params["id"] == store.id
    assert store_params["region"] == ""
    assert store_params["name"] == "카페 서늘"
    assert store_params["address"] == "서울시 강남구"
    assert store_params["store_type"] == "CAFE"
    assert store_params["status"] == "ONBOARDING"

    policy_params = policy_stmt.compile().params
    assert policy_params["id"] == policy_id
    assert policy_params["store_id"] == store.id
    # 매장 대표 정책(store-level) — aircon_id가 NULL이어야 매장 전체에 적용된다.
    assert policy_params["aircon_id"] is None
    assert policy_params["name"] == "Dashboard Default Policy"
    assert policy_params["mode"] == "AUTO_CONTROL"
    assert policy_params["status"] == "ACTIVE"
    assert policy_params["min_target_temp"] == Decimal("24.00")
    assert policy_params["max_target_temp"] == Decimal("26.00")
    assert policy_params["default_target_temp"] == Decimal("25.00")
    # 매장 INSERT와 정책 INSERT는 한 세션에서 한 번만 커밋된다(정책 없는 매장이 남지 않는다).
    assert session_factory.commits == 1


def test_create_does_not_write_the_entity_timestamps():
    """`created_at`/`updated_at` 은 `.values()` 에 없다 — DB 시계(`server_default now()`)다.

    엔티티가 두 값을 들고 오지만 **저장을 지시하지 않는다**. 매장 목록이
    `order_by(stores.created_at desc)` 로 정렬하므로 앱 시계와 DB 시계가 섞이면
    이행 경계에서 순서가 흔들린다(clock 규약 §6 판정 (b)).

    같은 계약을 `tests/unit/test_orm_conventions.py` 의 `_CANON_CRUD_ADAPTERS` 여섯째
    칸(C 슬롯의 db_owned)이 **컬럼 집합으로** 잰다 — 여기는 실제 발행된 INSERT 로 한 번 더 잰다.
    """
    store = _new_store()
    session_factory = FakeSessionFactory(_row_for(store))

    PostgresStoreRepository(session_factory).create(store)

    store_params = session_factory.statements[0].compile().params
    assert "created_at" not in store_params
    assert "updated_at" not in store_params


def test_broken_schedule_json_is_translated_to_a_typed_error():
    """저장된 `schedule` 이 지금 값객체를 못 통과하면 **번역 없는 500 이 아니라 409** 다.

    관용으로 바꾸는 게 아니다 — 여전히 막는다. 바뀐 것은 막힌 이유가 읽히는 것뿐이고,
    복구 경로는 아직 없다(08 문서 D2 · 정본 통일 PR 로 접었다).

    이 한 자리(`_store`)가 슬롯 넷을 덮으므로, 막히는 다섯 경로(영업시간 저장 · 스케줄
    저장 · 매장 커미셔닝 · 초대 발급 · 사장님 합류)가 **같은 코드**를 낸다.
    """
    store = _new_store()
    row = _row_for(store)
    # `hours` 는 목록이어야 한다 — 문자열이 들어저장된 행을 흉내 낸다. 마이그레이션·시드·
    # 직접 SQL, 그리고 **값 규칙을 조이는 순간**에 실재할 수 있는 모양이다.
    row["schedule"] = {"operating": {"hours": "깨진 값"}, "temperature": {"default_c": 24.0}}

    try:
        PostgresStoreRepository(FakeSessionFactory(row)).create(store)
    except AppException as exc:
        assert exc.error_code is StoreErrorCode.STORE_SCHEDULE_CORRUPTED
    else:
        raise AssertionError("깨진 schedule 인데 통과했다")
