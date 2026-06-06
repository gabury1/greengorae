from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, RowMapping

from ports.models import SensorReport
from domain.models import CommandLog, SensorReportRecord
from ports.repository import SensorRepository


class PostgresRepository(SensorRepository):
    def __init__(self, database_url: str):
        self.engine = create_engine(database_url, pool_pre_ping=True)

    def verify_ready(self) -> None:
        with self.engine.connect() as conn:
            missing_tables = conn.execute(
                text(
                    """
                    select required.name
                    from (
                        values
                            ('public.alembic_version'),
                            ('runtime.sensor_reports'),
                            ('runtime.command_logs')
                    ) as required(name)
                    where to_regclass(required.name) is null
                    """
                )
            ).scalars().all()
            if missing_tables:
                joined = ", ".join(missing_tables)
                raise RuntimeError(
                    f"PostgreSQL schema is not ready. Missing: {joined}. "
                    "Run `uv run alembic upgrade head` before starting the app."
                )

    def save_report(self, report: SensorReport) -> None:
        timestamp = self._to_utc(report.timestamp)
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
            rows = conn.execute(
                text(
                    """
                    select *
                    from runtime.sensor_reports
                    order by id desc
                    limit :limit
                    """
                ),
                {"limit": limit},
            ).mappings().all()
        result = [self._report_record(row) for row in rows]
        result.reverse()
        return result

    def get_latest_report(self) -> Optional[SensorReport]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select *
                    from runtime.sensor_reports
                    order by id desc
                    limit 1
                    """
                )
            ).mappings().first()
        if row is None:
            return None
        return SensorReport(
            hub_id=row["hub_id"],
            node_id=row["node_id"],
            node_type=row["node_type"],
            temperature=self._float_or_none(row["temperature"]),
            humidity=self._float_or_none(row["humidity"]),
            lux=self._float_or_none(row["lux"]),
            battery_voltage=self._float_or_none(row["battery_voltage"]),
            ble_rssi=row["ble_rssi"],
            wifi_rssi=row["wifi_rssi"],
            free_heap=row["free_heap"],
            uptime_ms=row["uptime_ms"],
            timestamp=row["timestamp"],
        )

    def get_latest_by_node(self) -> dict[str, SensorReportRecord]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    select distinct on (node_id) *
                    from runtime.sensor_reports
                    order by node_id, id desc
                    """
                )
            ).mappings().all()
        return {row["node_id"]: self._report_record(row) for row in rows}

    def save_command_log(self, log: CommandLog) -> None:
        with self.engine.begin() as conn:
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
                    "created_at": self._to_utc(log.created_at),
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
            rows = conn.execute(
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
            ).mappings().all()
        return [
            CommandLog(
                id=row["id"],
                cmd_id=row["cmd_id"],
                hub_id=row["hub_id"],
                target=row["target"],
                type=row["type"],
                payload=row["payload"] or "",
                status=row["status"],
                created_at=self._iso_or_none(row["created_at"]),
                acked_at=self._iso_or_none(row["acked_at"]),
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
            temperature=PostgresRepository._float_or_none(row["temperature"]),
            humidity=PostgresRepository._float_or_none(row["humidity"]),
            lux=PostgresRepository._float_or_none(row["lux"]),
            battery_voltage=PostgresRepository._float_or_none(row["battery_voltage"]),
            ble_rssi=row["ble_rssi"],
            wifi_rssi=row["wifi_rssi"],
            free_heap=row["free_heap"],
            uptime_ms=row["uptime_ms"],
            timestamp=PostgresRepository._iso_or_none(row["timestamp"]) or "",
        )

    @staticmethod
    def _float_or_none(value: object) -> Optional[float]:
        if value is None:
            return None
        if isinstance(value, Decimal):
            return float(value)
        return value  # type: ignore[return-value]

    @staticmethod
    def _iso_or_none(value: object) -> Optional[str]:
        if value is None:
            return None
        if isinstance(value, datetime):
            return value.isoformat()
        return str(value)

    @staticmethod
    def _to_utc(value: object) -> datetime:
        if value is None:
            return datetime.now(timezone.utc)
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if isinstance(value, datetime):
            if value.tzinfo is None:
                return value.replace(tzinfo=timezone.utc)
            return value.astimezone(timezone.utc)
        raise TypeError(f"Unsupported datetime value: {value!r}")
