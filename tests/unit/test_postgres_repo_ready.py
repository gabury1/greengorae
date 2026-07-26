from __future__ import annotations

from typing import Any

from app.core.adapters.outbound.persistence.postgres_schema_readiness import PostgresSchemaReadiness


class FakeScalarResult:
    def all(self) -> list[str]:
        return []


class FakeResult:
    def scalars(self) -> FakeScalarResult:
        return FakeScalarResult()


class FakeConnection:
    def __init__(self, engine: "FakeEngine"):
        self.engine = engine

    def execute(self, statement, params: dict[str, Any] | None = None) -> FakeResult:
        # ORM 전환(raw text() → Core values()+to_regclass) 후 테이블 이름은 바인드
        # 파라미터로 실리므로, 일반 str(statement)엔 `:param_N`만 보이고 리터럴 값이
        # 안 보인다. literal_binds=True로 재컴파일해 실제 검사 대상 테이블 이름이
        # SQL 문자열에 그대로 드러나게 한다 — 검증 의도(모든 필수 테이블을 훑는가)는 그대로.
        self.engine.sql = str(statement.compile(compile_kwargs={"literal_binds": True}))
        return FakeResult()

    def __enter__(self) -> "FakeConnection":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        return None


class FakeEngine:
    def __init__(self):
        self.sql = ""

    def connect(self) -> FakeConnection:
        return FakeConnection(self)


def test_verify_ready_checks_all_tables_required_by_wired_api_surfaces():
    engine = FakeEngine()
    repo = PostgresSchemaReadiness(engine)

    repo.verify_ready()

    required_tables = [
        "public.members",
        "public.stores",
        "public.memberships",
        "public.store_invitations",
        "public.refresh_tokens",
        "public.aircons",
        "public.hubs",
        "public.nodes",
        "public.sensor_readings",
        "public.control_policies",
        "public.comfort_feedback",
        "public.dashboard_ac_control_requests",
        "public.control_decisions",
        "public.device_commands",
        "runtime.sensor_reports",
        "runtime.command_logs",
    ]
    for table_name in required_tables:
        assert table_name in engine.sql
