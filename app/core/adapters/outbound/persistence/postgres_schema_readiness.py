"""adapters/outbound · Postgres 스키마 준비 프로브 — `PostgresRepository` 가 아니다.

기동 시 여러 도메인에 걸친 필수 테이블(`_REQUIRED_TABLES`)이 실제로 있는지 한 번의 왕복으로
묻는다. 저장하거나 조회하는 도메인 데이터가 없다 — 대상 자체가 "테이블이 있나 없나"라
어느 한 저장소 포트에도 속하지 않는다(그래서 이 파일이 `repositories/` 폴더가 아니라
`persistence/` 최상위에 있다).

- 업무 판정을 지지 않는다. 있는 판정은 "필수 테이블이 다 있나"뿐이고, 없으면 그 자리에서
  `AppException(InfraErrorCode.DB_NOT_READY)` 로 fail-fast 한다 — 도메인 규칙을 평가하지
  않는다.
- 호출자는 HTTP 요청이 아니라 `container.build_app_container()`(앱 기동 시퀀스)다. 그래서
  여기서 던지는 예외는 `error_handler.py` 의 HTTP 응답 경로에 닿지 않고, `main.py` 의
  lifespan 이 기동 자체를 실패시킨다(클래스 docstring 의 근거 문단 참조).
"""

from __future__ import annotations

import logging

from sqlalchemy import Text, column, func, select, values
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
    ):
        self.engine = engine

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
