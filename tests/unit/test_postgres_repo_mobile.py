from __future__ import annotations

from decimal import Decimal
from typing import Any

from sqlalchemy.dialects import postgresql

from app.core.adapters.outbound.persistence.queries.postgres_feedback_queries import PostgresFeedbackQueries
from app.core.adapters.outbound.persistence.queries.postgres_store_queries import PostgresStoreQueries


def _pg_literal_sql(statement) -> str:
    """Core statement를 postgresql 방언 + 리터럴 바인딩으로 컴파일한 SQL 문자열(소문자).

    ORM 전환 후 raw `text()`가 사라져 interval·jsonb 연산자 리터럴이 익명 바인드
    파라미터 뒤에 숨는다. literal_binds=True로 재컴파일해 실제 값과 pg 전용
    연산자(`->>`)가 SQL 문자열에 드러나게 한다.
    """
    return str(
        statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    ).lower()


class FakeResult:
    def __init__(
        self,
        row: dict[str, Any] | None = None,
        rows: list[dict[str, Any]] | None = None,
    ):
        self.row = row
        self.rows = rows or []

    def mappings(self) -> "FakeResult":
        return self

    def first(self) -> dict[str, Any] | None:
        return self.row

    def all(self) -> list[dict[str, Any]]:
        return self.rows

    def scalar_one(self):
        return 1


class FakeExecutor:
    """engine.connect()/begin() 과 session_factory() 양쪽이 여는 컨텍스트의 대역."""

    def __init__(self, db: "FakeDb"):
        self.db = db

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        sql = str(statement)
        self.db.calls.append((sql, params or {}))
        # 구조·바인드값 검증(예: reasoning->>'avoided_runtime_min' 표현식)을 위해
        # statement 객체 자체도 보관 — str(statement)만으로는 익명 리터럴이 안 보인다.
        self.db.statements.append(statement)
        lowered = sql.lower()
        # ORM 전환(raw text() → Core select()) 후 stores 테이블에 "s" 별칭이 더는
        # 붙지 않고, control_policies도 "cp"가 아니라 원래 이름으로 참조된다.
        if "control_policies.min_target_temp" in lowered and "latest_sensor" not in lowered:
            # get_settings 조회 — home_snapshot 쿼리(latest_sensor 포함)와 구분한다.
            # 범위 밖 legacy 온도(min=10, max=40)를 주입해 읽기 경로가 검증으로 500나지
            # 않고 저장값을 보존하는지 검증한다.
            return FakeResult(self.db.settings_row)
        if "latest_sensor.temperature" in lowered:
            return FakeResult(
                {
                    "store_id": "store-1",
                    "store_name": "A PC방",
                    "store_status": "ACTIVE",
                    "active_policy_exists": True,
                    "min_target_temp": Decimal("24.0"),
                    "max_target_temp": Decimal("27.0"),
                    "latest_temperature_c": Decimal("25.0"),
                    "latest_humidity_percent": Decimal("48.0"),
                    "latest_sensor_seen_at": None,
                    "pause_reflected_at": None,
                    "last_applied_at": None,
                    "ac_count": 2,
                }
            )
        return FakeResult(rows=[])

    def commit(self) -> None:
        self.db.commits += 1

    def __enter__(self) -> "FakeExecutor":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeDb:
    """엔진(connect/begin)과 sessionmaker(호출) 양쪽 대역 — 실행 기록을 공유한다."""

    def __init__(self):
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.statements: list[Any] = []
        self.commits = 0
        self.settings_row: dict[str, Any] | None = {
            "business_hours": None,
            "min_target_temp": Decimal("24.0"),
            "max_target_temp": Decimal("27.0"),
        }

    def begin(self) -> FakeExecutor:
        return FakeExecutor(self)

    def connect(self) -> FakeExecutor:
        return FakeExecutor(self)

    def __call__(self) -> FakeExecutor:
        return FakeExecutor(self)


def build_store_queries():
    db = FakeDb()
    return PostgresStoreQueries(db), db


def build_feedback_queries():
    db = FakeDb()
    return PostgresFeedbackQueries(db), db


def test_recent_event_sources_query_uses_feedback_and_device_commands_only():
    queries, db = build_feedback_queries()

    queries.list_recent_event_sources(
        store_id="store-1",
        command_statuses=("ACKED",),
        command_types=("IR_SEND",),
        feedback_types=("TOO_HOT",),
        limit=20,
        after=None,
    )

    joined_sql = "\n".join(sql.lower() for sql, _ in db.calls)
    assert "from comfort_feedback" in joined_sql
    assert "from device_commands" in joined_sql
    assert "settings_update" not in joined_sql
    # 동점 처리까지 붙은 정렬이어야 커서 페이지가 성립한다 — `created_at` 만으로 자르면
    # 같은 시각 행의 순서가 질의마다 달라져 페이지 경계에서 겹치거나 빠진다.
    assert "order by anon_1.created_at desc, anon_1.source_type, anon_1.source_id" in joined_sql
    # 자르기가 SQL 안에 있다(호출자가 준 limit 이 바인드로 나간다). 이름 있는
    # `:limit` 하드코딩이었던 자리다 — 지금은 익명 바인드라 이름을 못박지 않는다.
    assert "limit :" in joined_sql


def test_mobile_home_snapshot_queries_recent_pause_without_decisions():
    queries, db = build_store_queries()

    snapshot = queries.get_store_status_snapshot("store-1")

    assert snapshot is not None
    joined_sql = "\n".join(sql.lower() for sql, _ in db.calls)
    # 절감 LATERAL 은 철거됐다 — 근거 테이블이 사라져 항상 빈 합계였고, 채우던 필드를
    # 읽는 곳도 0건이었다. 홈 화면 절감 조각은 insights 경로가 낸다.
    assert "control_decisions" not in joined_sql

    # ORM 전환 후 "30분 유효" interval과 jsonb `->>` 연산자는 func.make_interval(...)/
    # .astext로 표현돼 익명 리터럴 바인드 뒤에 숨는다 — postgresql 리터럴 컴파일로
    # 실제 값과 연산자가 SQL에 드러나는지 확인한다(구 raw text() 문자열 단언의 등가
    # 대체 — 자동제어 중지 요청 30분 유효 규칙 계약은 그대로).
    stmt = db.statements[-1]
    pg_sql = _pg_literal_sql(stmt)
    assert "make_interval(0, 0, 0, 0, 0, 30)" in pg_sql  # 30분 = comfort_feedback 최근 pause 유효기간


def test_get_settings_preserves_out_of_range_stored_temps():
    # 회귀: control_policies엔 16~30 CHECK가 없어 범위 밖 legacy 온도가 저장돼 있을 수
    # 있다. 읽기 경로가 TemperatureRange validator로 500나지 않고 저장값을 그대로
    # 반환해야 한다(strict write / lenient read).
    queries, db = build_store_queries()
    db.settings_row = {
        "business_hours": None,
        "min_target_temp": Decimal("10.0"),  # 16 미만
        "max_target_temp": Decimal("40.0"),  # 30 초과
    }

    settings = queries.get_settings("store-1")

    assert settings is not None
    assert settings.temperature_range is not None
    # clamp 없이 저장값 그대로 보존
    assert settings.temperature_range.min_c == 10.0
    assert settings.temperature_range.max_c == 40.0


def test_get_settings_treats_infinite_stored_temps_as_no_policy():
    # 회귀: DB CHECK(min ≤ default ≤ max 순서만 검사)는 min=-inf/max=+inf를 통과시켜
    # 비유한 값이 저장될 수 있다. 이 값이 응답까지 새면 JSONResponse 직렬화에서
    # `Out of range float values are not JSON compliant`로 500이 난다.
    # repo 경계에서 정책 없음(None)으로 차단해 500이 나지 않아야 한다.
    queries, db = build_store_queries()
    db.settings_row = {
        "business_hours": None,
        "min_target_temp": Decimal("-Infinity"),
        "max_target_temp": Decimal("Infinity"),
    }

    settings = queries.get_settings("store-1")

    assert settings is not None
    # 비유한 값은 보존 의미가 없으므로 정책 없음으로 방어
    assert settings.temperature_range is None
    # 응답 직렬화 시 500 유발 안 함(JSON 호환 검증)
    import json as _json

    _json.dumps(settings.model_dump())


def test_get_settings_treats_nan_stored_temps_as_no_policy():
    # 회귀: NaN은 CHECK(비교 false)가 막지만 방어 일관성을 위해 repo에서도 차단한다.
    queries, db = build_store_queries()
    db.settings_row = {
        "business_hours": None,
        "min_target_temp": Decimal("NaN"),
        "max_target_temp": Decimal("NaN"),
    }

    settings = queries.get_settings("store-1")

    assert settings is not None
    assert settings.temperature_range is None
    import json as _json

    _json.dumps(settings.model_dump())


def test_mobile_temperature_range_helper_blocks_nonfinite_preserves_finite():
    # finite 범위 밖 값은 보존, 비유한 값은 None.
    # NOTE 이 헬퍼는 이제 **조회 쪽 한 벌**이다. 쓰기 경로(retune 의 RETURNING 되읽기)는
    # 독립성 계약이 파일 단위라 자기 사본
    # (`PostgresControlPolicyRepository._temperature_range_or_none`)을 쓴다 — 그쪽 짝은
    # tests/unit/test_postgres_repo_temperature_range.py 가 잰다. 한쪽만 고치면
    # 읽기와 쓰기의 방어가 갈린다.
    assert (
        PostgresStoreQueries._mobile_temperature_range_or_none(
            Decimal("10.0"),
            Decimal("40.0"),
            context="test",
        ).min_c
        == 10.0
    )
    assert (
        PostgresStoreQueries._mobile_temperature_range_or_none(
            Decimal("Infinity"),
            Decimal("27.0"),
            context="test",
        )
        is None
    )
    assert (
        PostgresStoreQueries._mobile_temperature_range_or_none(
            Decimal("24.0"),
            Decimal("-Infinity"),
            context="test",
        )
        is None
    )
    assert (
        PostgresStoreQueries._mobile_temperature_range_or_none(
            None,
            Decimal("27.0"),
            context="test",
        )
        is None
    )
