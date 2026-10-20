"""노드 하나의 최신 센서값을 뽑는 LATERAL 의 단일 소유자."""

from sqlalchemy import ColumnElement, Lateral, select

from app.core.adapters.outbound.persistence.orm.telemetry import SensorReadingRow


def latest_reading_of_node(node_id: ColumnElement) -> Lateral:
    """`node_id` 노드의 가장 최근 측정 한 건 — `ix_sensor_readings_node_measured_at` 을 탄다.

    최신은 측정 시각 내림차순, 같은 시각이면 id 내림차순의 1위다. 여러 노드의 이것을 모아
    **같은 순서로** 다시 1위를 고르면 그 노드들의 전체 이력에서 바로 고른 것과 같은 행이 된다.

    매장 · 에어컨의 최신 센서값을 「센서값 ⋈ 노드 ⋈ 매장」 조인 하나로 고르면 매장 조건이
    조인 너머에 있어 플래너가 노드 인덱스를 못 쓰고 PK `(measured_at, id)` 를 역방향으로
    훑는다 — 센서값이 없는 매장이면 테이블 끝까지 간다. 노드를 먼저 고르고 이 LATERAL 을
    노드마다 붙이면 노드 하나당 인덱스에서 한 건씩만 읽는다.

    Args:
        node_id: 바깥 FROM 에 있는 노드의 id 컬럼. 이 LATERAL 은 그 노드 바로 뒤에 붙인다.
    """
    sensor_readings = SensorReadingRow.__table__
    return (
        select(
            sensor_readings.c.id,
            sensor_readings.c.temperature,
            sensor_readings.c.humidity,
            sensor_readings.c.measured_at,
        )
        .where(sensor_readings.c.node_id == node_id)
        .order_by(sensor_readings.c.measured_at.desc(), sensor_readings.c.id.desc())
        .limit(1)
        .lateral("node_reading")
    )
