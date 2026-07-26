from __future__ import annotations

import logging

from sqlalchemy import text
from sqlalchemy.engine import Engine

_logger = logging.getLogger(__name__)


class PostgresSchemaReadiness:
    """앱 전역 DB 스키마 준비 상태를 점검하는 fail-fast 프로브.

    어느 저장소 포트도 구현하지 않는다 — 여러 도메인에 걸친 16개 테이블을 한 번에 훑어
    container가 다른 저장소를 만들기 전에 존재 여부만 확인하는 것이 유일한 책임이다
    (도메인별 저장소로 쪼개면 그 각각이 자기 테이블만 보게 되어 기동 순서가 꼬인다).
    """

    def __init__(
        self,
        engine: Engine,
    ):
        # 엔진은 container.py가 프로세스 단일 인스턴스로 만들어 주입한다 — 자원은
        # 컨테이너가 소유한다(부품 공통 규칙 §② 조립하기 전에 — Container).
        # 여기서 엔진을 새로 만들면 test_orm_conventions.py의
        # test_create_engine_only_in_container 래칫이 잡는다.
        # ⚠️ 이 주석에 그 함수명을 여는괄호까지 붙여 쓰지 마라 — 래칫이 adapters/
        #    안에서 그 문자열을 줄 단위로 스캔하므로 주석도 위반으로 센다.
        #    (이 경고를 처음 쓸 때 예시를 그대로 적었다가 실제로 걸렸다.)
        self.engine = engine

    def verify_ready(self) -> None:
        with self.engine.connect() as conn:
            missing_tables = (
                conn.execute(
                    text(
                        """
                    select required.name
                    from (
                        values
                            ('public.alembic_version'),
                            ('public.members'),
                            ('public.stores'),
                            ('public.memberships'),
                            ('public.store_invitations'),
                            ('public.refresh_tokens'),
                            ('public.aircons'),
                            ('public.hubs'),
                            ('public.nodes'),
                            ('public.sensor_readings'),
                            ('public.control_policies'),
                            ('public.comfort_feedback'),
                            ('public.dashboard_ac_control_requests'),
                            ('public.control_decisions'),
                            ('public.device_commands'),
                            ('runtime.sensor_reports'),
                            ('runtime.command_logs')
                    ) as required(name)
                    where to_regclass(required.name) is null
                    """
                    )
                )
                .scalars()
                .all()
            )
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
