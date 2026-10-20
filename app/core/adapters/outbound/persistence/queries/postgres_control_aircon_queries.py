"""adapters/outbound · PostgresRepository — `ControlAirconQueries` 의 Postgres 구현."""

from __future__ import annotations


from sqlalchemy import select, true
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.device import AirconRow, NodeRow
from app.core.adapters.outbound.persistence.support.latest_reading import latest_reading_of_node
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
        nodes = NodeRow.__table__
        aircons = AirconRow.__table__

        # 에어컨의 센서 노드마다 최신 1건을 붙인 뒤 그중 최신 — 에어컨당 한 행이다.
        #
        # D-aircon 판정(잔류·질의조건): node_type == "SENSOR_NODE"(IR_NODE 제외)와
        # aircon.store_id == store_id는 둘 다 행 자체를 정하는 필터다. 빼고 도메인에서
        # 다시 고르려면 sensor_readings 전체(시계열 대량 축적 — orm/telemetry.py PK가
        # (measured_at, id) 복합인 hypertable, 노드당 unique 제약 없음 — ORM 확인)를
        # 끌어와야 한다 — 행 폭증.
        #
        # D-aircon 판정(잔류·질의조건): "에어컨의 현재 온도 = 그 에어컨 센서의 가장
        # 최근 측정값"이라는 대표 행 선택도 SQL 안에서 정한다 — 최근 측정시각(동률이면 id)
        # 내림차순의 1위다. 도메인에서 "최신"을 다시 고르려면 노드별 전체 이력을 끌어와야
        # 한다 — 행 폭증. 이 값은 제어 판단이 직접 읽는 입력이라(GetControlStatusUsecase
        # 경유) 정확성 문제이기도 하다.
        #
        # 매장 조건을 에어컨에 걸고 노드 → 센서값 순으로 내려간다. 센서값에서 출발해
        # 조인하면 매장 조건이 조인 너머라 노드 인덱스를 못 쓰고 이력을 통째로 훑는다.
        node_reading = latest_reading_of_node(nodes.c.id)
        latest = (
            select(node_reading.c.temperature, node_reading.c.measured_at)
            .select_from(nodes.join(node_reading, true()))
            .where(nodes.c.aircon_id == aircons.c.id, nodes.c.node_type == "SENSOR_NODE")
            .order_by(node_reading.c.measured_at.desc(), node_reading.c.id.desc())
            .limit(1)
            .lateral("latest")
        )

        stmt = (
            select(
                aircons.c.name.label("aircon_name"),
                latest.c.temperature.label("temp"),
                latest.c.measured_at.label("measured_at"),
            )
            # 안쪽 조인이라 센서 리딩이 없는 에어컨은 행이 안 생긴다(포트 계약).
            .select_from(aircons.join(latest, true()))
            .where(
                aircons.c.store_id == store_id,
                # `status == "ACTIVE"` — 철거·교체된 에어컨이 목록으로 새지 않게. 형제 조회
                # 셋이 같은 필터를 걸고(`postgres_store_queries` 둘 ·
                # `postgres_insights_queries`) 여기만 빠져 있었다. 행 자체를 정하는
                # 필터라 여기 남는다. `postgres_device_command_queries` 는 일부러 안
                # 건다 — 그쪽은 상태를 술어에서 빼고 값으로 실어 나른다(그 슬롯
                # docstring).
                aircons.c.status == "ACTIVE",
            )
            .order_by(aircons.c.id)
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
