"""PostgresTelemetryRepository — TelemetryRepository 포트의 Postgres 구현.

센서 원격측정 3테이블(sensor_readings·runtime.sensor_reports·runtime.command_logs)의
쓰기·조회만 진다. 업무 판정은 하지 않는다 — 규칙은 usecase/도메인 서비스가 이미 적용한
뒤 이 저장소를 부르므로, 여기서는 변환과 왕복만 한다.

- Row 매핑은 postgres_device_command_repository.py와 이 파일이 함께 쓰는 row_converters를 그대로 import한다
  (사본 금지 — 저장소마다 타임존 처리가 갈리는 것을 막기 위함, row_converters.py 상단 경고 참조).
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.engine import Engine, RowMapping
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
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
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    insert into sensor_readings (id, node_id, temperature, humidity, extra, measured_at)
                    values (:id, :node_id, :temperature, :humidity, cast(:extra as jsonb), :measured_at)
                    """
                ),
                {
                    "id": str(uuid7()),
                    "node_id": str(node_id),
                    "temperature": temperature,
                    "humidity": humidity,
                    "extra": json.dumps(extra) if extra is not None else None,
                    "measured_at": _to_utc(measured_at) or datetime.now(timezone.utc),
                },
            )

    def save_report(self, report: SensorReport) -> None:
        timestamp = _to_utc(report.timestamp)
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    insert into runtime.sensor_reports (
                        hub_id, node_id, node_type, temperature, humidity, lux,
                        battery_voltage, ble_rssi, wifi_rssi, free_heap, uptime_ms, timestamp
                    )
                    values (
                        :hub_id, :node_id, :node_type, :temperature, :humidity, :lux,
                        :battery_voltage, :ble_rssi, :wifi_rssi, :free_heap, :uptime_ms, :timestamp
                    )
                    """
                ),
                {
                    "hub_id": report.hub_id,
                    "node_id": report.node_id,
                    "node_type": report.node_type,
                    "temperature": report.temperature,
                    "humidity": report.humidity,
                    "lux": report.lux,
                    "battery_voltage": report.battery_voltage,
                    "ble_rssi": report.ble_rssi,
                    "wifi_rssi": report.wifi_rssi,
                    "free_heap": report.free_heap,
                    "uptime_ms": report.uptime_ms,
                    "timestamp": timestamp,
                },
            )

    def get_reports(self, limit: int = 100) -> list[SensorReportRecord]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        """
                    select *
                    from runtime.sensor_reports
                    order by id desc
                    limit :limit
                    """
                    ),
                    {"limit": limit},
                )
                .mappings()
                .all()
            )
        result = [self._report_record(row) for row in rows]
        result.reverse()
        return result

    def get_max_cmd_id(self) -> int:
        with self.engine.connect() as conn:
            return conn.execute(
                text("select coalesce(max(cmd_id), 0) from runtime.command_logs")
            ).scalar_one()

    def save_command_log(self, log: CommandLog) -> None:
        # cmd_id는 1~65535 순환 채번 — 한 바퀴 돌면 같은 번호가 재사용된다.
        # ack를 영영 못 받은 옛 pending이 부분 UNIQUE (hub_id, cmd_id)를 점유하면
        # 재사용 번호 INSERT가 충돌해 발행이 전멸 → 죽은 pending(ack TTL 한참 경과)을
        # timeout으로 밀어내고 새 명령을 기록한다. (2026-07-04 라이브: 6/10부터 155건 잔존 실증)
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    update runtime.command_logs
                       set status = 'timeout'
                     where hub_id = :hub_id and cmd_id = :cmd_id and status = 'pending'
                    """
                ),
                {"hub_id": log.hub_id, "cmd_id": log.cmd_id},
            )
            conn.execute(
                text(
                    """
                    insert into runtime.command_logs (
                        cmd_id, hub_id, target, type, payload, status, created_at
                    )
                    values (
                        :cmd_id, :hub_id, :target, :type, :payload, :status, :created_at
                    )
                    """
                ),
                {
                    "cmd_id": log.cmd_id,
                    "hub_id": log.hub_id,
                    "target": log.target,
                    "type": log.type,
                    "payload": log.payload,
                    "status": log.status,
                    "created_at": _to_utc(log.created_at),
                },
            )

    def update_command_ack(self, hub_id: str, cmd_id: int, success: bool) -> None:
        status = "success" if success else "fail"
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    update runtime.command_logs
                    set status = :status,
                        acked_at = now()
                    where hub_id = :hub_id
                      and cmd_id = :cmd_id
                      and status = 'pending'
                    """
                ),
                {"status": status, "hub_id": hub_id, "cmd_id": cmd_id},
            )

    def get_command_logs(self, hub_id: str, limit: int = 50) -> list[CommandLog]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        """
                    select *
                    from runtime.command_logs
                    where hub_id = :hub_id
                    order by id desc
                    limit :limit
                    """
                    ),
                    {"hub_id": hub_id, "limit": limit},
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
        with self.engine.connect() as conn:
            store_exists = conn.execute(
                text("select exists(select 1 from stores where id = :store_id)"),
                {"store_id": store_id},
            ).scalar_one()

            if not store_exists:
                # '매장 없음'을 반환값(None)에 실으면 호출자마다 디코딩 가드가 필요해지고,
                # 소비처가 그 신호를 서로 다르게(에러/무시) 다뤄 계약이 흐려진다. 여기서 확정한다.
                raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)

            rows = (
                conn.execute(
                    text(
                        """
                    select
                        sr.id::text as id,
                        sr.node_id::text as node_id,
                        sr.temperature,
                        sr.humidity,
                        sr.measured_at,
                        sr.extra
                    from sensor_readings sr
                    join nodes n on n.id = sr.node_id
                    -- B-a: 매장 귀속은 허브 소속 기준 — aircon 페어링 경로면
                    -- 언페어된(aircon_id null) 노드의 로그가 사라진다 (제품 결정: 유지)
                    join hubs h on h.id = n.hub_id and h.store_id = :store_id
                    where n.node_type = 'SENSOR_NODE'
                    order by sr.measured_at desc, sr.id desc
                    limit :limit
                    """
                    ),
                    {"store_id": store_id, "limit": limit},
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
