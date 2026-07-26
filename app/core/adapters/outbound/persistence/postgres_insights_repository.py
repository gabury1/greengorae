"""InsightsRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from typing import Optional

from sqlalchemy import DateTime, Integer, Text, case, cast, exists, func, literal, select
from sqlalchemy.dialects.postgresql import INTERVAL
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.persistence.orm.control import (
    ControlDecisionRow,
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.orm.device import AirconRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.row_converters import _float_or_none
from app.core.ports.contracts.dashboard import (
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

        stores = StoreRow.__table__
        aircons = AirconRow.__table__
        decisions = ControlDecisionRow.__table__
        commands = DeviceCommandRow.__table__

        with self.session_factory() as session:
            store_exists = session.execute(
                select(exists(select(literal(1)).where(stores.c.id == store_id)))
            ).scalar_one()

            if not store_exists:
                # '매장 없음'을 반환값(None)에 실으면 호출자마다 디코딩 가드가 필요해지고,
                # 소비처가 그 신호를 서로 다르게(에러/무시) 다뤄 계약이 흐려진다. 여기서 확정한다.
                raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)

            active_ac_count = session.execute(
                select(func.count())
                .select_from(aircons)
                .where(aircons.c.store_id == store_id, aircons.c.status == "ACTIVE")
            ).scalar_one()

            # 오늘 하루 창(매장 로컬이 아니라 DB now() 기준) — date_trunc('day', now())에
            # `type_=DateTime`을 명시해야 `+` 연산이 datetime-interval 산술로 해석된다.
            # `interval '1 day'`는 `CAST('1 day' AS INTERVAL)`로 등가 표현(캘린더 1일,
            # 초 단위 make_interval(secs=>86400)이 아니다 — DST 경계에서 값이 갈린다).
            today_start = func.date_trunc("day", func.now(), type_=DateTime(timezone=True))
            today_end = today_start + cast(literal("1 day"), INTERVAL)

            # command_issued=true인 판단 중, ACKED로 확인된 명령이 붙은 것만 후보로 삼는다.
            # DISTINCT ON (id)로 판단 하나당 한 행만 남기되, 여러 명령이 붙은 경우 가장
            # 최근 확인(coalesce(acked_at, created_at) desc)한 명령을 대표로 남긴다.
            latest_decisions = (
                select(
                    decisions.c.id,
                    decisions.c.store_id,
                    decisions.c.aircon_id,
                    decisions.c.decided_action,
                    decisions.c.reasoning,
                    decisions.c.cycle_at,
                )
                .select_from(decisions.join(commands, commands.c.decision_id == decisions.c.id))
                .where(
                    decisions.c.store_id == store_id,
                    decisions.c.command_issued.is_(True),
                    commands.c.status == "ACKED",
                    decisions.c.cycle_at >= today_start,
                    decisions.c.cycle_at < today_end,
                )
                .distinct(decisions.c.id)
                .order_by(
                    decisions.c.id,
                    func.coalesce(commands.c.acked_at, commands.c.created_at).desc(),
                )
            ).subquery("cd")

            # avoided_runtime_min은 reasoning(JSONB)의 자유 텍스트 필드라 숫자 형태(`^[0-9]+$`)일
            # 때만 int로 캐스팅한다 — 아닌 값이 섞여도 캐스팅 예외로 조회 전체가 죽지 않게.
            avoided_raw = latest_decisions.c.reasoning["avoided_runtime_min"].astext
            avoided_runtime_min = case(
                (avoided_raw.regexp_match(r"^[0-9]+$"), cast(avoided_raw, Integer)),
                else_=None,
            ).label("avoided_runtime_min")

            rows = (
                session.execute(
                    select(
                        cast(latest_decisions.c.aircon_id, Text).label("aircon_id"),
                        latest_decisions.c.decided_action,
                        avoided_runtime_min,
                        aircons.c.rated_kw,
                    )
                    .select_from(latest_decisions.join(aircons, aircons.c.id == latest_decisions.c.aircon_id))
                    .where(latest_decisions.c.store_id == store_id)
                    .order_by(latest_decisions.c.cycle_at.asc(), latest_decisions.c.id.asc())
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
