"""PostgresTelemetryRepository — TelemetryRepository 포트의 Postgres 구현.

센서 원격측정 3테이블(sensor_readings·runtime.sensor_reports·runtime.command_logs)의
쓰기·조회만 진다. 업무 판정은 하지 않는다 — 규칙은 usecase/도메인 서비스가 이미 적용한
뒤 이 저장소를 부르므로, 여기서는 변환과 왕복만 한다.

- 질의는 SQLAlchemy Core `select()`/`insert()`/`update()` 표현식(ORM 엔티티
  `__table__`)으로 짠다 — 손으로 쓴 질의문 없음. `runtime.sensor_reports`·
  `runtime.command_logs`는 `orm/telemetry.py`가 이미 `__table_args__ = {"schema":
  "runtime"}`로 선언해 두어, `__table__`을 쓰면 스키마가 저절로 따라온다.
- Row 매핑은 postgres_device_command_repository.py와 이 파일이 함께 쓰는 row_converters를 그대로 import한다
  (사본 금지 — 저장소마다 타임존 처리가 갈리는 것을 막기 위함, row_converters.py 상단 경고 참조).
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import Text, cast, exists, func, insert, select, update
from sqlalchemy.engine import Engine, RowMapping
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.persistence.orm.device import HubRow, NodeRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.orm.telemetry import (
    CommandLogRow,
    SensorReadingRow,
    SensorReportRow,
)
from app.core.adapters.outbound.persistence.row_converters import (
    _float,
    _float_or_none,
    _iso_or_none,
    _to_utc,
)
from app.core.domain.models import CommandLog, SensorReportRecord
from app.core.ports.contracts.dashboard import SensorReadingLogView
from app.core.ports.contracts.sensor_report import SensorReport
from app.core.ports.repositories.telemetry_repository import TelemetryRepository


class PostgresTelemetryRepository(TelemetryRepository):
    def __init__(self, engine: Engine):
        # 엔진은 container.py가 프로세스 단일 인스턴스로 만들어 주입한다 — 자원은
        # 컨테이너가 소유한다(부품 공통 규칙 §② 조립하기 전에 — Container).
        self.engine = engine

    def save_sensor_reading(
        self,
        node_id,
        temperature,
        humidity,
        extra,
        measured_at,
    ) -> None:
        sensor_readings = SensorReadingRow.__table__
        with self.engine.begin() as conn:
            conn.execute(
                insert(sensor_readings).values(
                    id=uuid7(),
                    node_id=str(node_id),
                    temperature=temperature,
                    humidity=humidity,
                    # extra는 JSONB 컬럼(orm/telemetry.py) — dict를 그대로 넘기면 드라이버가
                    # json 직렬화를 진다(구 코드의 수동 json.dumps + cast(jsonb)와 동일 결과).
                    extra=extra,
                    # D-telemetry 발견(사소, 판정 아님): `_to_utc(measured_at)`가 이미
                    # `None`이면 `datetime.now(timezone.utc)`를 반환하고(row_converters.py
                    # 참조) 항상 truthy한 datetime을 내므로, 뒤의 `or datetime.now(...)`는
                    # 절대 타지 않는 죽은 분기다. 동작은 같아 고치지 않고 사실만 남긴다.
                    measured_at=_to_utc(measured_at) or datetime.now(timezone.utc),
                )
            )

    def save_report(self, report: SensorReport) -> None:
        sensor_reports = SensorReportRow.__table__
        timestamp = _to_utc(report.timestamp)
        with self.engine.begin() as conn:
            conn.execute(
                insert(sensor_reports).values(
                    hub_id=report.hub_id,
                    node_id=report.node_id,
                    node_type=report.node_type,
                    temperature=report.temperature,
                    humidity=report.humidity,
                    lux=report.lux,
                    battery_voltage=report.battery_voltage,
                    ble_rssi=report.ble_rssi,
                    wifi_rssi=report.wifi_rssi,
                    free_heap=report.free_heap,
                    uptime_ms=report.uptime_ms,
                    timestamp=timestamp,
                )
            )

    def get_reports(self, limit: int = 100) -> list[SensorReportRecord]:
        sensor_reports = SensorReportRow.__table__
        with self.engine.connect() as conn:
            rows = (
                conn.execute(select(sensor_reports).order_by(sensor_reports.c.id.desc()).limit(limit))
                .mappings()
                .all()
            )
        result = [self._report_record(row) for row in rows]
        result.reverse()
        return result

    def get_max_cmd_id(self) -> int:
        command_logs = CommandLogRow.__table__
        with self.engine.connect() as conn:
            return conn.execute(select(func.coalesce(func.max(command_logs.c.cmd_id), 0))).scalar_one()

    def save_command_log(self, log: CommandLog) -> None:
        # cmd_id는 1~65535 순환 채번 — 한 바퀴 돌면 같은 번호가 재사용된다.
        # ack를 영영 못 받은 옛 pending이 부분 UNIQUE (hub_id, cmd_id)를 점유하면
        # 재사용 번호 INSERT가 충돌해 발행이 전멸 → 죽은 pending(ack TTL 한참 경과)을
        # timeout으로 밀어내고 새 명령을 기록한다. (2026-07-04 라이브: 6/10부터 155건 잔존 실증)
        #
        # D-telemetry 판정(잔류·원자성): "죽은 pending을 timeout으로 밀어내고 같은
        # (hub_id, cmd_id)로 새 명령을 넣는다"는 UPDATE 다음 INSERT 두 문장이
        # `engine.begin()` 트랜잭션 하나로 묶여 있다. 도메인으로 "먼저 죽은 pending
        # 조회 → 판정 → timeout 처리 → INSERT" 왕복으로 쪼개면, 그 사이에 같은
        # (hub_id, cmd_id) 재사용 INSERT가 동시에 들어와 부분 UNIQUE 충돌이 다시
        # 발행 전멸로 이어질 수 있다(위 155건 잔존 실측이 그 사고 재현 조건).
        command_logs = CommandLogRow.__table__
        with self.engine.begin() as conn:
            conn.execute(
                update(command_logs)
                .where(
                    command_logs.c.hub_id == log.hub_id,
                    command_logs.c.cmd_id == log.cmd_id,
                    command_logs.c.status == "pending",
                )
                .values(status="timeout")
            )
            conn.execute(
                insert(command_logs).values(
                    cmd_id=log.cmd_id,
                    hub_id=log.hub_id,
                    target=log.target,
                    type=log.type,
                    payload=log.payload,
                    status=log.status,
                    created_at=_to_utc(log.created_at),
                )
            )

    def update_command_ack(self, hub_id: str, cmd_id: int, success: bool) -> None:
        status = "success" if success else "fail"
        command_logs = CommandLogRow.__table__
        with self.engine.begin() as conn:
            conn.execute(
                update(command_logs)
                .where(
                    command_logs.c.hub_id == hub_id,
                    command_logs.c.cmd_id == cmd_id,
                    command_logs.c.status == "pending",
                )
                .values(status=status, acked_at=func.now())
            )

    def get_command_logs(self, hub_id: str, limit: int = 50) -> list[CommandLog]:
        command_logs = CommandLogRow.__table__
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    select(command_logs)
                    .where(command_logs.c.hub_id == hub_id)
                    .order_by(command_logs.c.id.desc())
                    .limit(limit)
                )
                .mappings()
                .all()
            )
        return [
            CommandLog(
                id=row["id"],
                cmd_id=row["cmd_id"],
                hub_id=row["hub_id"],
                target=row["target"],
                type=row["type"],
                payload=row["payload"] or "",
                status=row["status"],
                created_at=_iso_or_none(row["created_at"]),
                acked_at=_iso_or_none(row["acked_at"]),
            )
            for row in rows
        ]

    def list_dashboard_sensor_reading_logs(
        self,
        store_id: str,
        limit: int = 100,
        cursor: str | None = None,
    ) -> list[SensorReadingLogView]:
        # D-telemetry 발견(버그, 은수 판단 대기 — 판정 아님): `cursor` 인자가 시그니처엔
        # 있지만 아래 쿼리 어디에서도 쓰이지 않는다. 호출부
        # `get_sensor_reading_logs_usecase.py`는 자기 docstring에서 "커서 페이지네이션으로
        # 조회"라 밝히고 실제로 `cursor`를 그대로 이 메서드에 전달하는데, 여기서 조용히
        # 버려진다 — 매 호출이 항상 최신 `limit`건만 반환해 두 번째 페이지 요청도 첫
        # 페이지와 같은 결과를 받는다. 동작 변경(실제 커서 필터 추가)은 응답 계약에
        # 영향을 줄 수 있어 이번 작업 범위에서 고치지 않는다 — 사실만 남긴다.
        stores = StoreRow.__table__
        sensor_readings = SensorReadingRow.__table__
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        with self.engine.connect() as conn:
            store_exists = conn.execute(select(exists().where(stores.c.id == store_id))).scalar_one()

            if not store_exists:
                # '매장 없음'을 반환값(None)에 실으면 호출자마다 디코딩 가드가 필요해지고,
                # 소비처가 그 신호를 서로 다르게(에러/무시) 다뤄 계약이 흐려진다. 여기서 확정한다.
                #
                # D-telemetry 판정(해당없음 — 이미 포트 계약대로): usecase docstring
                # ("매장이 없으면 도메인 에러를 던진다")을 그대로 이행한다. 옮길 곳이 없다.
                raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)

            rows = (
                conn.execute(
                    select(
                        cast(sensor_readings.c.id, Text).label("id"),
                        cast(sensor_readings.c.node_id, Text).label("node_id"),
                        sensor_readings.c.temperature,
                        sensor_readings.c.humidity,
                        sensor_readings.c.measured_at,
                        sensor_readings.c.extra,
                    )
                    .select_from(
                        sensor_readings.join(nodes, nodes.c.id == sensor_readings.c.node_id).join(
                            # B-a: 매장 귀속은 허브 소속 기준 — aircon 페어링 경로면
                            # 언페어된(aircon_id null) 노드의 로그가 사라진다 (제품 결정: 유지)
                            #
                            # D-telemetry 판정(잔류·질의조건): 이 join 조건(hub_id 경유
                            # 매장 귀속) + 아래 node_type 필터를 빼고 도메인에서 매장 것만
                            # 고르려면 sensor_readings 전체(시계열 대량 축적, orm/telemetry.py
                            # 의 PK가 (measured_at, id) 복합인 hypertable)를 끌어와 매장별로
                            # 앱에서 걸러야 한다 — 행 폭증.
                            hubs,
                            (hubs.c.id == nodes.c.hub_id) & (hubs.c.store_id == store_id),
                        )
                    )
                    .where(nodes.c.node_type == "SENSOR_NODE")
                    .order_by(sensor_readings.c.measured_at.desc(), sensor_readings.c.id.desc())
                    .limit(limit)
                )
                .mappings()
                .all()
            )

        return [
            SensorReadingLogView(
                id=row["id"],
                node_id=row["node_id"],
                temperature_c=_float(row["temperature"]),
                humidity_percent=_float_or_none(row["humidity"]),
                measured_at=_iso_or_none(row["measured_at"]) or "",
                extra=row["extra"],
            )
            for row in rows
        ]

    @staticmethod
    def _report_record(row: RowMapping) -> SensorReportRecord:
        return SensorReportRecord(
            id=row["id"],
            hub_id=row["hub_id"],
            node_id=row["node_id"],
            node_type=row["node_type"],
            temperature=_float_or_none(row["temperature"]),
            humidity=_float_or_none(row["humidity"]),
            lux=_float_or_none(row["lux"]),
            battery_voltage=_float_or_none(row["battery_voltage"]),
            ble_rssi=row["ble_rssi"],
            wifi_rssi=row["wifi_rssi"],
            free_heap=row["free_heap"],
            uptime_ms=row["uptime_ms"],
            timestamp=_iso_or_none(row["timestamp"]) or "",
        )
