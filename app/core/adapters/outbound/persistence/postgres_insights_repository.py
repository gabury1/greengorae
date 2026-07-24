"""InsightsRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import text
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.persistence.row_converters import _float_or_none
from app.core.ports.read_models.dashboard import (
    SavingsCandidateView,
    SavingsEstimateInputsView,
)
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
    ) -> Optional[SavingsEstimateInputsView]:
        if period != "today":
            return None

        with self.session_factory() as session:
            store_exists = session.execute(
                text("select exists(select 1 from stores where id = :store_id)"),
                {"store_id": store_id},
            ).scalar_one()

            if not store_exists:
                # '매장 없음'을 반환값(None)에 실으면 호출자마다 디코딩 가드가 필요해지고,
                # 소비처가 그 신호를 서로 다르게(에러/무시) 다뤄 계약이 흐려진다. 여기서 확정한다.
                raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)

            active_ac_count = session.execute(
                text(
                    """
                    select count(*)
                    from aircons
                    where store_id = :store_id
                      and status = 'ACTIVE'
                    """
                ),
                {"store_id": store_id},
            ).scalar_one()

            rows = (
                session.execute(
                    text(
                        """
                    select
                        cd.aircon_id::text as aircon_id,
                        cd.decided_action,
                        case
                            when cd.reasoning->>'avoided_runtime_min' ~ '^[0-9]+$'
                                then (cd.reasoning->>'avoided_runtime_min')::int
                            else null
                        end as avoided_runtime_min,
                        a.rated_kw
                    from (
                        select distinct on (cd.id)
                            cd.id,
                            cd.store_id,
                            cd.aircon_id,
                            cd.decided_action,
                            cd.reasoning,
                            cd.cycle_at
                        from control_decisions cd
                        join device_commands dc on dc.decision_id = cd.id
                        where cd.store_id = :store_id
                          and cd.command_issued = true
                          and dc.status = 'ACKED'
                          and cd.cycle_at >= date_trunc('day', now())
                          and cd.cycle_at < date_trunc('day', now()) + interval '1 day'
                        order by cd.id, coalesce(dc.acked_at, dc.created_at) desc
                    ) cd
                    join aircons a on a.id = cd.aircon_id
                    where cd.store_id = :store_id
                    order by cd.cycle_at asc, cd.id asc
                    """
                    ),
                    {"store_id": store_id},
                )
                .mappings()
                .all()
            )

        return SavingsEstimateInputsView(
            active_ac_count=active_ac_count,
            candidates=[
                SavingsCandidateView(
                    aircon_id=row["aircon_id"],
                    decided_action=row["decided_action"],
                    avoided_runtime_min=row["avoided_runtime_min"],
                    rated_kw=_float_or_none(row["rated_kw"]),
                )
                for row in rows
            ],
        )
