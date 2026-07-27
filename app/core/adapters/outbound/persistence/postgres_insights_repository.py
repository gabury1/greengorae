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
        # D-insights 판정(회수 후보 — 죽은 코드, 은수 판단 대기): 이 분기는 지금
        # 실행되지 않는다. 유일한 두 호출자를 실측했다 —
        # `get_savings_estimate_usecase.py:21-22`가 period != "today"면 이 저장소를
        # 부르기도 전에 `AppException(DASHBOARD_INVALID_PERIOD)`를 먼저 던지고,
        # `get_store_status_snapshot_usecase.py:284`는 리터럴 `"today"`만 넘긴다.
        # 즉 "period가 today가 아니면 어떻게 하나"라는 판정이 이미 usecase에 있고,
        # 여기 이 분기는 그 판정과 중복이며 도달 불가능하다. 포트 시그니처
        # (`insights_repository.py`)는 비-Optional `SavingsEstimateInputsView`를
        # 약속하는데 이 분기는 `None`을 반환해 타입 계약과도 어긋난다. 포트/usecase
        # 파일은 이번 작업 범위 밖(다른 에이전트 담당)이라 여기서 지우지 않고
        # 사실만 남긴다 — 지우려면 포트 반환 타입도 함께 손봐야 한다.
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
                #
                # D-insights 판정(해당없음 — 이미 포트 계약대로): 이 예외는 SQL이 새로
                # 만든 판정이 아니라 `insights_repository.py` 포트 docstring이 명시한
                # 계약("매장이 없으면 ... AppException을 던진다")을 그대로 이행한 것이다.
                # 옮길 곳이 없다 — 여기가 그 계약의 유일한 이행 지점이다.
                raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)

            # D-insights 판정(판정 아님 — 단순 상태 필터): "활성 에어컨 수"를 세는
            # `status == "ACTIVE"` 필터는 매장당 에어컨 수가 소량이라 옮겨도 행 폭증이
            # 없다(`postgres_store_repository.py:755` ac_stats와 동일 조건 반복이지만
            # 갈리는 값이 아니라 위험도 없다) — 다만 COUNT 집계 자체가 굳이 도메인으로
            # 옮길 실익이 없는 단순 조회라 그대로 둔다.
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
            #
            # D-insights 판정(잔류·질의조건): command_issued/ACKED 필터 +
            # DISTINCT ON + order by를 빼고 도메인에서 "오늘 이 매장의 판단 중 실행되고
            # ACK까지 확인된 것"을 다시 고르려면, 오늘 하루 치 control_decisions 전체
            # (no-op 판단 포함, 제어 tick마다 쌓이는 시계열)를 device_commands와 함께
            # 끌어와야 한다 — 매장당 하루 판단 수가 aircon 수 × tick 주기로 늘어나는
            # 만큼 가져오는 행이 폭증한다. 이 저장소가 절감 산정의 정본 입력이다
            # (SavingsEstimateService가 소비 — savings_estimate_service.py) —
            # `postgres_store_repository.py:759`의 유사 집계(SUM)와 절감 산정 규칙이
            # 갈라져 있다는 기존 보고가 그대로 적용된다(그 파일의 SAVING_ACTIONS 필터
            # 부재는 이 쪽이 아니라 domain SavingsEstimateService.SAVING_ACTIONS가 이미
            # 갖고 있어 문제 없음 — `savings_estimate_service.py:13,25-27` 실측).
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
            #
            # D-insights 판정(잔류·파싱 방어): `postgres_store_repository.py:914`의
            # "판정(D-store, 파싱 실패 삼킴)"과 같은 성질 — reasoning은 JSONB 자유
            # 텍스트라 스키마가 값 형태를 보장 못 한다. 정규식 가드를 도메인으로
            # 옮기면 이 매핑이 SQL 표현식이 아니라 Python 쪽 try/except가 되는 것뿐이라
            # 옮길 실익이 없고, 여기 두면 "숫자 아니면 None"이 캐스팅 시도 전에 결정돼
            # 예외 발생 자체가 없다(SQL이 CASE로 already 안전).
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
