"""PostgresDeviceCommandQueries — DeviceCommandQueries 포트의 Postgres 구현.

수동 제어의 "쏠 수 있는 대상"(에어컨+IR 노드+허브 조인) 투영만 진다. 쓰기는 없다 —
device_commands 레코드 생성·ACK/실패 마킹은 postgres_device_command_repository.py 소관이며,
그쪽과는 파일 단위로 남남이다(import-linter 독립성 계약).

- 질의는 SQLAlchemy Core `select()` 표현식(ORM 엔티티 `__table__`)으로 짠다 — 손으로 쓴
  질의문 없음.
- 대상 조회 본문은 정본 쪽도 INSERT 전에 그대로 필요해서, 접두사 없는 공유 모듈
  device_command_projections.py 에 있다(사본 금지 — 양쪽에서 조인·정렬 조건이 갈리는 것을
  막기 위함).
"""

from __future__ import annotations

from typing import Optional

from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.device_command_projections import (
    _fetch_manual_control_target,
)
from app.core.ports.contracts.dashboard import ManualControlTargetView
from app.core.ports.queries.device_command_queries import DeviceCommandQueries


class PostgresDeviceCommandQueries(DeviceCommandQueries):
    """정본 저장소(`PostgresDeviceCommandRepository`)와 같은 `sessionmaker`를 받는다.

    `command_ack_ttl_seconds`는 받지 않는다 — 명령 INSERT의 expires_at 계산에만 쓰이는
    값이라 조회 쪽에서는 죽은 인자가 된다.

    읽기 메서드뿐이라 `write_tx()`를 쓰지 않는다 — `session_factory()`를 직접 열어 커밋 없이
    `with` 종료 시 Session.close()의 암묵적 rollback으로 닫힌다(정본 쪽 "메서드 하나 =
    Session 하나" 경계 그대로).
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
    ):
        self.session_factory = session_factory

    def get_dashboard_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> Optional[ManualControlTargetView]:
        with self.session_factory() as session:
            return _fetch_manual_control_target(session, store_id, aircon_id)
