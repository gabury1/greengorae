from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, RowMapping
from uuid6 import uuid7

from app.core.ports.models import SensorReport
from app.core.domain.models import (
    CommandLog,
    ComfortFeedback,
    DashboardAircon,
    DashboardCommandLog,
    DashboardDeviceSummary,
    DashboardHub,
    DashboardNode,
    DashboardPolicySummary,
    DashboardSensorReadingLog,
    DashboardStoreDetail,
    DashboardStoreSummary,
    MobileSettings,
    MobileTemperatureRange,
    SensorReportRecord,
)
from app.core.ports.repository import SensorRepository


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
                from app.common.error import AppException, InfraErrorCode
                raise AppException(InfraErrorCode.DB_NOT_READY)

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

    def list_dashboard_store_summaries(self) -> list[DashboardStoreSummary]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    select
                        s.id::text as id,
                        s.name,
                        s.region,
                        s.status,
                        count(distinct h.id) filter (where h.status = 'ONLINE') as online_hub_count,
                        count(distinct h.id) as total_hub_count,
                        count(distinct n.id) filter (where n.status = 'ONLINE') as online_node_count,
                        count(distinct n.id) as total_node_count
                    from stores s
                    left join hubs h on h.store_id = s.id
                    left join aircons a on a.store_id = s.id
                    left join nodes n on n.aircon_id = a.id
                    group by s.id, s.name, s.region, s.status, s.created_at
                    order by s.created_at desc
                    """
                )
            ).mappings().all()

        return [
            DashboardStoreSummary(
                id=row["id"],
                name=row["name"],
                region=row["region"],
                status=row["status"],
                devices=DashboardDeviceSummary(
                    online_hub_count=row["online_hub_count"],
                    total_hub_count=row["total_hub_count"],
                    online_node_count=row["online_node_count"],
                    total_node_count=row["total_node_count"],
                ),
            )
            for row in rows
        ]

    def get_dashboard_store_detail(self, store_id: str) -> Optional[DashboardStoreDetail]:
        with self.engine.connect() as conn:
            store = conn.execute(
                text(
                    """
                    select
                        id::text as id,
                        name,
                        address,
                        region,
                        store_type,
                        status
                    from stores
                    where id = :store_id
                    """
                ),
                {"store_id": store_id},
            ).mappings().first()

            if store is None:
                return None

            aircons = conn.execute(
                text(
                    """
                    select
                        id::text as id,
                        name,
                        brand,
                        protocol,
                        status,
                        install_location
                    from aircons
                    where store_id = :store_id
                    order by name
                    """
                ),
                {"store_id": store_id},
            ).mappings().all()

            hubs = conn.execute(
                text(
                    """
                    select
                        id::text as id,
                        name,
                        status,
                        firmware_version,
                        last_seen_at
                    from hubs
                    where store_id = :store_id
                    order by name
                    """
                ),
                {"store_id": store_id},
            ).mappings().all()

            nodes = conn.execute(
                text(
                    """
                    select
                        n.id::text as id,
                        n.aircon_id::text as aircon_id,
                        n.hub_id::text as hub_id,
                        n.name,
                        n.node_type,
                        n.status,
                        n.firmware_version,
                        n.last_seen_at
                    from nodes n
                    join aircons a on a.id = n.aircon_id
                    where a.store_id = :store_id
                    order by n.node_type, n.name nulls last, n.id
                    """
                ),
                {"store_id": store_id},
            ).mappings().all()

            policy = conn.execute(
                text(
                    """
                    select
                        id::text as id,
                        mode,
                        status,
                        min_target_temp,
                        max_target_temp,
                        default_target_temp
                    from control_policies
                    where store_id = :store_id
                      and aircon_id is null
                      and status = 'ACTIVE'
                    order by created_at desc
                    limit 1
                    """
                ),
                {"store_id": store_id},
            ).mappings().first()

        return DashboardStoreDetail(
            id=store["id"],
            name=store["name"],
            address=store["address"],
            region=store["region"],
            store_type=store["store_type"],
            status=store["status"],
            aircons=[
                DashboardAircon(
                    id=row["id"],
                    name=row["name"],
                    brand=row["brand"],
                    protocol=row["protocol"],
                    status=row["status"],
                    install_location=row["install_location"],
                )
                for row in aircons
            ],
            hubs=[
                DashboardHub(
                    id=row["id"],
                    name=row["name"],
                    status=row["status"],
                    firmware_version=row["firmware_version"],
                    last_seen_at=self._iso_or_none(row["last_seen_at"]),
                )
                for row in hubs
            ],
            nodes=[
                DashboardNode(
                    id=row["id"],
                    aircon_id=row["aircon_id"],
                    hub_id=row["hub_id"],
                    name=row["name"],
                    node_type=row["node_type"],
                    status=row["status"],
                    firmware_version=row["firmware_version"],
                    last_seen_at=self._iso_or_none(row["last_seen_at"]),
                )
                for row in nodes
            ],
            control_policy=(
                DashboardPolicySummary(
                    id=policy["id"],
                    mode=policy["mode"],
                    status=policy["status"],
                    min_target_temp=self._float_or_none(policy["min_target_temp"]),
                    max_target_temp=self._float_or_none(policy["max_target_temp"]),
                    default_target_temp=self._float_or_none(policy["default_target_temp"]),
                )
                if policy is not None
                else None
            ),
        )

    def list_dashboard_command_logs(
        self,
        store_id: str,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Optional[list[DashboardCommandLog]]:
        with self.engine.connect() as conn:
            store_exists = conn.execute(
                text("select exists(select 1 from stores where id = :store_id)"),
                {"store_id": store_id},
            ).scalar_one()

            if not store_exists:
                return None

            rows = conn.execute(
                text(
                    """
                    select
                        dc.id::text as id,
                        dc.command_type,
                        dc.source,
                        dc.status,
                        dc.aircon_id::text as aircon_id,
                        dc.node_id::text as node_id,
                        dc.hub_id::text as hub_id,
                        dc.payload,
                        dc.sent_at,
                        dc.acked_at,
                        dc.error_message as failure_reason,
                        dc.created_at
                    from device_commands dc
                    left join aircons direct_aircon on direct_aircon.id = dc.aircon_id
                    left join nodes target_node on target_node.id = dc.node_id
                    left join aircons node_aircon on node_aircon.id = target_node.aircon_id
                    left join hubs target_hub on target_hub.id = dc.hub_id
                    left join control_decisions decision on decision.id = dc.decision_id
                    where direct_aircon.store_id = :store_id
                       or node_aircon.store_id = :store_id
                       or target_hub.store_id = :store_id
                       or decision.store_id = :store_id
                    order by dc.created_at desc, dc.id desc
                    limit :limit
                    """
                ),
                {"store_id": store_id, "limit": limit},
            ).mappings().all()

        return [
            DashboardCommandLog(
                id=row["id"],
                command_type=row["command_type"],
                source=row["source"],
                status=row["status"],
                aircon_id=row["aircon_id"],
                node_id=row["node_id"],
                hub_id=row["hub_id"],
                payload=row["payload"] or {},
                sent_at=self._iso_or_none(row["sent_at"]),
                acked_at=self._iso_or_none(row["acked_at"]),
                failure_reason=row["failure_reason"],
                created_at=self._iso_or_none(row["created_at"]) or "",
            )
            for row in rows
        ]

    def list_dashboard_sensor_reading_logs(
        self,
        store_id: str,
        limit: int = 100,
        cursor: str | None = None,
    ) -> Optional[list[DashboardSensorReadingLog]]:
        with self.engine.connect() as conn:
            store_exists = conn.execute(
                text("select exists(select 1 from stores where id = :store_id)"),
                {"store_id": store_id},
            ).scalar_one()

            if not store_exists:
                return None

            rows = conn.execute(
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
                    join aircons a on a.id = n.aircon_id
                    where a.store_id = :store_id
                      and n.node_type = 'SENSOR_NODE'
                    order by sr.measured_at desc, sr.id desc
                    limit :limit
                    """
                ),
                {"store_id": store_id, "limit": limit},
            ).mappings().all()

        return [
            DashboardSensorReadingLog(
                id=row["id"],
                node_id=row["node_id"],
                temperature_c=self._float(row["temperature"]),
                humidity_percent=self._float_or_none(row["humidity"]),
                measured_at=self._iso_or_none(row["measured_at"]) or "",
                extra=row["extra"],
            )
            for row in rows
        ]

    def create_comfort_feedback(
        self,
        store_id: str,
        member_id: str,
        feedback_type: str,
    ) -> ComfortFeedback:
        feedback_id = uuid7()
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    """
                    insert into comfort_feedback (
                        id, store_id, member_id, feedback_type
                    )
                    values (
                        :id, :store_id, :member_id, :feedback_type
                    )
                    returning
                        id,
                        store_id,
                        member_id,
                        feedback_type,
                        created_at
                    """
                ),
                {
                    "id": feedback_id,
                    "store_id": store_id,
                    "member_id": member_id,
                    "feedback_type": feedback_type,
                },
            ).mappings().one()

        return ComfortFeedback(
            id=row["id"],
            store_id=row["store_id"],
            member_id=row["member_id"],
            feedback_type=row["feedback_type"],
            created_at=row["created_at"],
        )

    def get_mobile_settings(self, store_id: str) -> Optional[MobileSettings]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    select
                        s.business_hours,
                        cp.min_target_temp,
                        cp.max_target_temp
                    from stores s
                    left join control_policies cp
                      on cp.store_id = s.id
                     and cp.aircon_id is null
                     and cp.status = 'ACTIVE'
                    where s.id = :store_id
                    limit 1
                    """
                ),
                {"store_id": store_id},
            ).mappings().first()

        if row is None or row["min_target_temp"] is None or row["max_target_temp"] is None:
            return None

        return MobileSettings(
            temperature_range=MobileTemperatureRange(
                min_c=self._float_or_none(row["min_target_temp"]),
                max_c=self._float_or_none(row["max_target_temp"]),
            ),
            business_hours=row["business_hours"] or self._empty_business_hours(),
        )

    def update_mobile_temperature_range(
        self,
        store_id: str,
        min_c: float,
        max_c: float,
    ) -> Optional[MobileTemperatureRange]:
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    """
                    update control_policies
                    set
                        min_target_temp = :min_c,
                        max_target_temp = :max_c,
                        default_target_temp = greatest(
                            :min_c,
                            least(default_target_temp, :max_c)
                        ),
                        updated_at = now()
                    where store_id = :store_id
                      and aircon_id is null
                      and status = 'ACTIVE'
                    returning min_target_temp, max_target_temp
                    """
                ),
                {"store_id": store_id, "min_c": min_c, "max_c": max_c},
            ).mappings().first()

        if row is None:
            return None

        return MobileTemperatureRange(
            min_c=self._float_or_none(row["min_target_temp"]),
            max_c=self._float_or_none(row["max_target_temp"]),
        )

    @staticmethod
    def _empty_business_hours() -> dict:
        return {
            "weekly": {
                "mon": None,
                "tue": None,
                "wed": None,
                "thu": None,
                "fri": None,
                "sat": None,
                "sun": None,
            },
            "overrides": [],
        }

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
    def _float(value: object) -> float:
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
