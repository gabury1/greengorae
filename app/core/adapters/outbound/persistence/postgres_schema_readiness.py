"""adapters/outbound · Postgres 스키마 준비 프로브 — `PostgresRepository` 가 아니다."""

from __future__ import annotations

import logging
import threading

from sqlalchemy import Text, column, func, literal_column, select, values
from sqlalchemy.engine import Engine

_logger = logging.getLogger(__name__)

# 점검 대상 테이블 — 여러 도메인에 걸친 스키마 준비 여부를 한 번에 훑는다
# (스키마.테이블 표기: `to_regclass`가 search_path가 아니라 이 표기로 스키마를 구분한다).
_REQUIRED_TABLES = (
    "public.alembic_version",
    "public.members",
    "public.stores",
    "public.memberships",
    "public.store_invitations",
    "public.refresh_tokens",
    "public.aircons",
    # 공간(존) — `aircons.zone_id` 가 이 테이블을 FK 로 참조한다. 없는 채로 뜨면 에어컨
    # 배정·존 조회가 전부 터지므로 기동 단계에서 잡는다.
    "public.zones",
    # 기기 대장 — `hubs`/`nodes` 가 이 테이블을 FK 로 참조한다. 없는 채로 뜨면 첫
    # announce 의 upsert 가 FK 위반으로 터지므로 기동 단계에서 잡는다.
    "public.devices",
    "public.hubs",
    "public.nodes",
    "public.sensor_readings",
    "public.control_policies",
    "public.comfort_feedback",
    "public.device_commands",
    "runtime.command_logs",
)


class PostgresSchemaReadiness:
    """앱 전역 DB 스키마 준비 상태를 점검하는 fail-fast 프로브.

    어느 저장소 포트도 구현하지 않는다 — 여러 도메인에 걸친 필요한 테이블들을 한 번에 훑어
    container가 다른 저장소를 만들기 전에 존재 여부만 확인하는 것이 유일한 책임이다
    (도메인별 저장소로 쪼개면 그 각각이 자기 테이블만 보게 되어 기동 순서가 꼬인다).

    주요 협력자: `engine`(container 소유의 프로세스 단일 인스턴스, 부품 공통 규칙 §②
    Container). 여기서 엔진을 새로 만들면 `test_orm_conventions.py` 의
    `test_create_engine_only_in_container` 래칫이 잡는다 — 그 래칫은 adapters/ 안의
    주석까지 줄 단위로 스캔하므로, 그 함수명을 여는괄호까지 붙여 주석에 적지 마라.
    """

    def __init__(
        self,
        engine: Engine,
        *,
        ping_timeout_seconds: float = 2.0,
    ):
        self.engine = engine
        # `ping` 의 시간 제한(초). 연결을 기다리는 시간과 문장이 도는 시간을 모두 이 안에 묶는다.
        self.ping_timeout_seconds = ping_timeout_seconds
        # DB 에 닿아 보는 중인 스레드. 한 번에 하나만 둔다 — DB 가 응답 없이 멈추면 매달린 확인 하나가
        # 남고, 그동안 오는 확인은 새 연결을 열지 않고 바로 실패한다. 헬스 체크가 몇 초마다 와도 스레드 ·
        # 연결이 쌓이지 않는다. 데몬 스레드라 매달린 채로도 프로세스 종료를 붙잡지 않는다.
        self.ping_thread: threading.Thread | None = None
        self._ping_lock = threading.Lock()

    def ping(self) -> None:
        """DB 에 `SELECT 1` 을 한 번 친다. `ping_timeout_seconds` 안에 못 끝나면 `TimeoutError`.

        로드 밸런서 헬스 체크(`CheckDatabaseReadinessUsecase`)가 부른다. 연결 · 문장 실패는 드라이버
        예외 그대로 올라간다. 시간이 넘으면 기다리기만 그만둔다 — 매달린 연결은 그 스레드에 남아 있다가
        DB 가 답하거나 연결이 끊길 때 정리된다.
        """
        outcome: dict[str, BaseException] = {}

        def run() -> None:
            try:
                self._select_one()
            except BaseException as exc:
                outcome["error"] = exc

        with self._ping_lock:
            if self.ping_thread is not None and self.ping_thread.is_alive():
                raise TimeoutError("앞선 DB 확인이 아직 응답을 기다린다")
            thread = threading.Thread(target=run, name="db-ping", daemon=True)
            self.ping_thread = thread
            thread.start()
        thread.join(self.ping_timeout_seconds)
        if thread.is_alive():
            raise TimeoutError(f"DB 가 {self.ping_timeout_seconds}초 안에 답하지 않았다")
        if "error" in outcome:
            raise outcome["error"]

    def _select_one(self) -> None:
        timeout_ms = str(max(1, int(self.ping_timeout_seconds * 1000)))
        with self.engine.connect() as conn:
            # 문장 시간 제한을 이 트랜잭션에만 건다(`set_config(..., is_local=true)` = `SET LOCAL`).
            # 연결이 풀로 돌아가면 사라져 다른 저장소의 문장에는 번지지 않는다.
            conn.execute(select(func.set_config("statement_timeout", timeout_ms, True)))
            conn.execute(select(literal_column("1")))

    def verify_ready(self) -> None:
        # 이 파일에서만 참인 판단: 이건 "테이블의 데이터를 읽는 질의"가 아니라 "테이블이
        # 존재하는가"를 묻는 메타 질의라 ORM 매핑(Row)으로 표현할 대상이 없다 — 존재를
        # 확인하려는 그 테이블들 자체가 대상이므로, 그중 하나를 매핑해도 나머지는 못 덮는다.
        # 그래도 raw `text()` 문자열은 쓰지 않는다 — Core `values()`(VALUES 리터럴 테이블) +
        # `func.to_regclass()`로 표현하면 컬럼명 오타도 타입체커가 잡고, 한 왕복(round trip)도
        # 그대로 유지된다. 대안이었던 `sqlalchemy.inspect(engine).get_table_names()`는 스키마당
        # (public/runtime) 별도 조회가 필요해 기동 시 쿼리가 1회 → 최소 2회 이상으로 늘어나므로
        # 기각한다 — 이 프로브는 매 기동마다 도는 fail-fast 게이트라 왕복 수가 그대로 기동 지연이 된다.
        required = values(column("name", Text), name="required").data([(t,) for t in _REQUIRED_TABLES])
        stmt = select(required.c.name).where(func.to_regclass(required.c.name).is_(None))
        with self.engine.connect() as conn:
            missing_tables = conn.execute(stmt).scalars().all()
            _db_host = getattr(getattr(self.engine, "url", None), "host", None)
            if missing_tables:
                _logger.error(
                    "DB schema not ready",
                    extra={
                        "_obs": {
                            "event": "db_schema_check_failed",
                            "log_group": "system",
                            "payload": {
                                "database_host": _db_host,
                                "missing_tables": ",".join(missing_tables),
                            },
                        }
                    },
                )
                # D-device(D29) 대상 검토: 이 예외는 업무 판정이 아니라 인프라 상태(스키마
                # 부재)의 fail-fast다. InfraErrorCode도 채널 어휘가 아니고, 호출자는 HTTP
                # 요청이 아니라 container.build_app_container()(기동 시퀀스)다 — 여기서 던지면
                # main.py의 lifespan이 앱 기동 자체를 실패시킬 뿐, error_handler.py의 HTTP
                # 응답 경로에는 닿지 않는다. 그래서 이 자리는 대상에서 제외한다.
                from app.common.error import AppException, InfraErrorCode

                raise AppException(InfraErrorCode.DB_NOT_READY)
            _logger.info(
                "DB schema ready",
                extra={
                    "_obs": {
                        "event": "db_schema_ready",
                        "log_group": "system",
                        "payload": {
                            "database_host": _db_host,
                            "missing_tables": "",
                        },
                    }
                },
            )
