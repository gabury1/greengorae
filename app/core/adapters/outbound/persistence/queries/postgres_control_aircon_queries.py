"""adapters/outbound · PostgresRepository — `ControlAirconQueries` 의 Postgres 구현."""

from __future__ import annotations


from sqlalchemy import and_, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.device import AirconRow, NodeRow
from app.core.adapters.outbound.persistence.orm.telemetry import SensorReadingRow
from app.core.adapters.outbound.persistence.support.row_converters import _float_or_none
from app.core.ports.contracts.control import AirconTemperatureView
from app.core.ports.queries.control_aircon_queries import ControlAirconQueries


class PostgresControlAirconQueries(ControlAirconQueries):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(store 저장소와 동형).

    읽기 전용이라 커밋하지 않는다 — `with` 종료 시 Session.close()의 암묵 rollback으로 닫힌다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def get_store_aircon_temperatures(self, store_id: str) -> list[AirconTemperatureView]:
        """계약은 포트에 있다. 여기서는 그 모양을 SQL 로 어떻게 세우는지만 적는다."""
        sensor_readings = SensorReadingRow.__table__
        nodes = NodeRow.__table__
        aircons = AirconRow.__table__

        stmt = (
            select(
                aircons.c.name.label("aircon_name"),
                sensor_readings.c.temperature.label("temp"),
                sensor_readings.c.measured_at.label("measured_at"),
            )
            # D-aircon 판정(잔류·질의조건): node_type == "SENSOR_NODE"(IR_NODE 제외)와
            # aircon.store_id == store_id는 둘 다 이 join의 행 자체를 정하는 필터다.
            # 빼고 도메인에서 다시 고르려면 sensor_readings 전체(시계열 대량 축적 —
            # orm/telemetry.py PK가 (measured_at, id) 복합인 hypertable, 노드당 unique
            # 제약 없음 — ORM 확인)를 끌어와야 한다 — 행 폭증.
            .select_from(
                sensor_readings.join(
                    nodes,
                    and_(nodes.c.id == sensor_readings.c.node_id, nodes.c.node_type == "SENSOR_NODE"),
                ).join(
                    aircons,
                    # `status == "ACTIVE"` — 철거·교체된 에어컨이 목록으로 새지 않게. 형제 조회
                    # 셋이 같은 필터를 걸고(`postgres_store_queries` 둘 ·
                    # `postgres_insights_queries`) 여기만 빠져 있었다. 행 자체를 정하는
                    # 필터라 여기 남는다. `postgres_device_command_queries` 는 일부러 안
                    # 건다 — 그쪽은 상태를 술어에서 빼고 값으로 실어 나른다(그 슬롯
                    # docstring).
                    and_(
                        aircons.c.id == nodes.c.aircon_id,
                        aircons.c.store_id == store_id,
                        aircons.c.status == "ACTIVE",
                    ),
                )
            )
            # 에어컨당 최신 측정 한 행만 — DISTINCT ON으로 대표 행을 고르고,
            # 그 대표는 최근 측정시각(동률이면 id) 내림차순의 1위로 정한다.
            #
            # D-aircon 판정(잔류·질의조건): "에어컨의 현재 온도 = 그 에어컨 센서의 가장
            # 최근 측정값"이라는 대표 행 선택은 DISTINCT ON + order by가 SQL 안에서 정한다.
            # sensor_readings에 노드당 unique 제약이 없어(ORM 확인) 과거 측정이 계속
            # 쌓이므로, 도메인에서 "최신"을 다시 고르려면 노드별 전체 이력을 끌어와야
            # 한다 — 행 폭증. 이 값은 제어 판단이 직접 읽는 입력이라(GetControlStatusUsecase
            # 경유) 정확성 문제이기도 하다.
            .distinct(aircons.c.id)
            .order_by(
                aircons.c.id,
                sensor_readings.c.measured_at.desc(),
                sensor_readings.c.id.desc(),
            )
        )

        with self.session_factory() as session:
            rows = session.execute(stmt).mappings().all()

        result = []
        for row in rows:
            temp = _float_or_none(row["temp"])
            # "센서 리딩이 없는 에어컨은 목록에서 제외" — 포트가 명시한 계약이라 숨은 규칙이
            # 아니다. 온도가 비면 그 에어컨 자체를 안 싣는다(`AirconTemperatureView` 는 non-null).
            if temp is not None:
                result.append(
                    AirconTemperatureView(
                        aircon_name=row["aircon_name"],
                        temperature_c=temp,
                        measured_at=row["measured_at"],
                    )
                )
        return result
