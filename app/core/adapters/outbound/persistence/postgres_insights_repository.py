"""InsightsRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from sqlalchemy import exists, func, literal, select
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, StoreErrorCode
from app.core.adapters.outbound.persistence.orm.device import AirconRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.ports.contracts.dashboard import SavingsEstimateInputsView
from app.core.ports.repositories.insights_repository import InsightsRepository


class PostgresInsightsRepository(InsightsRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(store 저장소와 동형).

    읽기 전용이라 커밋하지 않는다 — `with` 종료 시 Session.close()의 암묵 rollback으로 닫힌다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def get_dashboard_savings_estimate_inputs(
        self,
        store_id: str,
        period: str,
    ) -> SavingsEstimateInputsView:
        """활성 에어컨 수만 세어 반환한다 — 절감 후보는 항상 비어 있다.

        예전에는 `control_decisions`에서 "오늘 ACK된 자동제어 판단"을 후보로 뽑고,
        각 판단의 `reasoning.avoided_runtime_min`을 절감 근거로 썼다. 그 테이블에
        쓰는 주체(자동제어)가 TG-222에서 철거되면서 후보는 항상 0건이 됐고,
        2026-06-10 실캡처 응답이 이미 `insufficient_data`였다. 조인만 남겨두면
        "빈 결과"와 "근거 없음"이 코드에서 구분되지 않으므로 조회 자체를 걷는다.

        `period`는 계약 호환을 위해 받기만 한다 — 유일한 호출자가 "today" 리터럴만
        넘기고, 후보가 없는 이상 기간이 결과를 바꾸지 않는다.
        """
        stores = StoreRow.__table__
        aircons = AirconRow.__table__

        with self.session_factory() as session:
            store_exists = session.execute(
                select(exists(select(literal(1)).where(stores.c.id == store_id)))
            ).scalar_one()

            if not store_exists:
                # '매장 없음'을 반환값에 실으면 호출자마다 디코딩 가드가 필요해지고,
                # 소비처가 그 신호를 서로 다르게(에러/무시) 다뤄 계약이 흐려진다. 여기서 확정한다.
                raise AppException(StoreErrorCode.DASHBOARD_STORE_NOT_FOUND)

            active_ac_count = session.execute(
                select(func.count())
                .select_from(aircons)
                .where(aircons.c.store_id == store_id, aircons.c.status == "ACTIVE")
            ).scalar_one()

        return SavingsEstimateInputsView(active_ac_count=active_ac_count, candidates=[])
