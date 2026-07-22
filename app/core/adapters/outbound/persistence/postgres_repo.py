from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Optional

from pydantic import ValidationError
from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import RowMapping
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.models import SensorReport
from app.core.domain.models import (
    CommandLog,
    ComfortFeedback,
    DashboardAircon,
    DashboardCommandLog,
    DashboardDeviceSummary,
    DashboardHub,
    DashboardManualControlRecords,
    DashboardManualControlTarget,
    DashboardMetric,
    DashboardNode,
    DashboardPolicySummary,
    DashboardSavingsCandidate,
    DashboardSavingsEstimateInputs,
    DashboardSensorReadingLog,
    DashboardStoreDetail,
    DashboardStoreOwner,
    DashboardStoreSummary,
    MobileHomeSnapshot,
    MobileHomeZoneSnapshot,
    MobileRecentEventSource,
    MobileSettings,
    MobileTemperatureRange,
    SensorReportRecord,
)
from app.core.ports.repositories.repository import SensorRepository
from app.core.domain.models.schedule import StoreSchedule

_logger = logging.getLogger(__name__)


class PostgresRepository(SensorRepository):
    def __init__(
        self,
        database_url: str,
        command_ack_ttl_seconds: int = 30,
        device_offline_threshold_seconds: int = 90,
        hub_offline_threshold_seconds: int = 900,
    ):
        # FIXME(G-1 God repo 분리): 엔진은 container 단독 소유여야 하는데 여기가 만들고 있다.
        #   container.py가 이 엔진을 sessionmaker(repo.engine)으로 빌려 쓰는 역전 구조다.
        #   tests/unit/test_orm_conventions.py::test_create_engine_only_in_container 가
        #   이걸 RED로 잡고 있다 — **정당한 red다. 테스트를 완화해 통과시키지 마라.**
        #   완화하면 렌즈 I의 래칫이 영구 무력화돼 신규 create_engine 위반을 못 잡는다.
        #   지금 안 터지는 이유: 엔진이 하나뿐이라 동작은 정상이다. 다만 이 저장소를
        #   도메인별로 쪼갤 때(G-1) 조각마다 엔진을 만들지 않으려면 소유권을 먼저 올려야 한다.
        #   → G-1에서 생성자를 sessionmaker 주입형으로 바꾸면 red가 초록이 된다.
        self.engine = create_engine(database_url, pool_pre_ping=True)
        # 수동 제어 명령 ACK 대기 TTL — INSERT 시 expires_at = now() + TTL 기록
        self.command_ack_ttl_seconds = command_ack_ttl_seconds
        # 노드 오프라인 판정 임계 — 센서 리포트 주기 기준, 조회 시 표시만 (DB status 불변)
        self.device_offline_threshold_seconds = device_offline_threshold_seconds
        # 허브 오프라인 판정 임계 — heartbeat(hub_status) 주기 5분×3 기준
        self.hub_offline_threshold_seconds = hub_offline_threshold_seconds

    def verify_ready(self) -> None:
        with self.engine.connect() as conn:
            missing_tables = (
                conn.execute(
                    text(
                        """
                    select required.name
                    from (
                        values
                            ('public.alembic_version'),
                            ('public.members'),
                            ('public.stores'),
                            ('public.memberships'),
                            ('public.store_invitations'),
                            ('public.refresh_tokens'),
                            ('public.aircons'),
                            ('public.hubs'),
                            ('public.nodes'),
                            ('public.sensor_readings'),
                            ('public.control_policies'),
                            ('public.comfort_feedback'),
                            ('public.dashboard_ac_control_requests'),
                            ('public.control_decisions'),
                            ('public.device_commands'),
                            ('runtime.sensor_reports'),
                            ('runtime.command_logs')
                    ) as required(name)
                    where to_regclass(required.name) is null
                    """
                    )
                )
                .scalars()
                .all()
            )
            _db_host = getattr(getattr(self.engine, "url", None), "host", None)
            if missing_tables:
                _logger.error(
                    "DB schema not ready",
                    extra={
                        "_obs": {
                            "event": "db_schema_check_failed",
                            "log_group": "system",
                            "payload": {
                                "database_host": _db_host,
                                "missing_tables": ",".join(missing_tables),
                            },
                        }
                    },
                )
                from app.common.error import AppException, InfraErrorCode

                raise AppException(InfraErrorCode.DB_NOT_READY)
            _logger.info(
                "DB schema ready",
                extra={
                    "_obs": {
                        "event": "db_schema_ready",
                        "log_group": "system",
                        "payload": {
                            "database_host": _db_host,
                            "missing_tables": "",
                        },
                    }
                },
            )

    def save_sensor_reading(
        self,
        node_id,
        temperature,
        humidity,
        extra,
        measured_at,
    ) -> None:
        import json as _json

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
                    "extra": _json.dumps(extra) if extra is not None else None,
                    "measured_at": self._to_utc(measured_at) or datetime.now(timezone.utc),
                },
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

    def get_latest_report(self) -> Optional[SensorReport]:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    select *
                    from runtime.sensor_reports
                    order by id desc
                    limit 1
                    """
                    )
                )
                .mappings()
                .first()
            )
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
            rows = (
                conn.execute(
                    text(
                        """
                    select distinct on (node_id) *
                    from runtime.sensor_reports
                    order by node_id, id desc
                    """
                    )
                )
                .mappings()
                .all()
            )
        return {row["node_id"]: self._report_record(row) for row in rows}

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

    def update_device_command_ack(self, hub_id: str, cmd_id: int, success: bool) -> None:
        status = "ACKED" if success else "FAILED"
        error_message = None if success else "MQTT ACK reported failure"
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    update device_commands
                    set status = :status,
                        acked_at = case when :status = 'ACKED' then now() else acked_at end,
                        error_message = coalesce(:error_message, error_message)
                    where hub_id = (select id from hubs where mac_address = :hub_id)
                      and payload->>'mqtt_cmd_id' = :cmd_id
                      and status in ('PENDING', 'SENT')
                    """
                ),
                {
                    "status": status,
                    "error_message": error_message,
                    "hub_id": hub_id,
                    "cmd_id": str(cmd_id),
                },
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
                created_at=self._iso_or_none(row["created_at"]),
                acked_at=self._iso_or_none(row["acked_at"]),
            )
            for row in rows
        ]

    def create_store(self, name: str, store_type: str, address: str) -> str:
        """매장 행과 기본 제어정책을 한 트랜잭션으로 생성하고 새 store_id를 반환한다."""
        store_id = str(uuid7())
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    INSERT INTO stores (id, name, address, region, store_type)
                    VALUES (cast(:id as uuid), :name, :address, '', :store_type)
                    """
                ),
                {
                    "id": store_id,
                    "name": name,
                    "address": address,
                    "store_type": store_type,
                },
            )
            conn.execute(
                text(
                    """
                    INSERT INTO control_policies (
                        id,
                        store_id,
                        aircon_id,
                        name,
                        mode,
                        status,
                        min_target_temp,
                        max_target_temp,
                        default_target_temp,
                        temperature_deadband_c,
                        min_command_interval_seconds,
                        business_hours_only,
                        parameters
                    )
                    VALUES (
                        cast(:id as uuid),
                        cast(:store_id as uuid),
                        null,
                        'Dashboard Default Policy',
                        'AUTO_CONTROL',
                        'ACTIVE',
                        24.00,
                        26.00,
                        25.00,
                        0.50,
                        300,
                        true,
                        jsonb_build_object('source', 'dashboard_store_create')
                    )
                    """
                ),
                {
                    "id": str(uuid7()),
                    "store_id": store_id,
                },
            )
        return store_id

    def list_store_summaries(self) -> list[DashboardStoreSummary]:
        """대시보드 매장 목록용 요약(상태·온라인 집계 포함) 리스트를 반환한다."""
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        """
                    select
                        s.id::text as id,
                        s.name,
                        s.region,
                        s.status,
                        -- BE7: ONLINE이라도 last_seen이 임계보다 오래되면 online에서 제외 (표시만)
                        -- 허브는 heartbeat(5분 주기) 기준 임계, 노드는 센서 리포트 기준 임계
                        count(distinct h.id) filter (
                            where h.status = 'ONLINE'
                              and coalesce(h.last_seen_at, h.created_at)
                                  >= now() - make_interval(secs => :hub_offline_threshold)
                        ) as online_hub_count,
                        count(distinct h.id) as total_hub_count,
                        count(distinct n.id) filter (
                            where n.status = 'ONLINE'
                              and coalesce(n.last_seen_at, n.created_at)
                                  >= now() - make_interval(secs => :offline_threshold)
                        ) as online_node_count,
                        count(distinct n.id) as total_node_count,
                        latest_sensor.temperature as latest_temperature,
                        latest_sensor.humidity as latest_humidity,
                        latest_sensor.measured_at as latest_measured_at
                    from stores s
                    left join hubs h on h.store_id = s.id
                    left join aircons a on a.store_id = s.id
                    left join nodes n on n.aircon_id = a.id
                    -- 최신 리딩은 '매장 소속 허브의 노드' 기준 — nodes.aircon_id는
                    -- nullable이라(페어링 전에도 리포트) aircon 경로면 누락이 생긴다
                    left join lateral (
                        select sr.temperature, sr.humidity, sr.measured_at
                        from sensor_readings sr
                        join nodes sn on sn.id = sr.node_id
                        join hubs sh on sh.id = sn.hub_id
                        where sh.store_id = s.id
                          and sn.node_type = 'SENSOR_NODE'
                        order by sr.measured_at desc, sr.id desc
                        limit 1
                    ) latest_sensor on true
                    group by s.id, s.name, s.region, s.status, s.created_at,
                             latest_sensor.temperature, latest_sensor.humidity, latest_sensor.measured_at
                    order by s.created_at desc
                    """
                    ),
                    {
                        "offline_threshold": self.device_offline_threshold_seconds,
                        "hub_offline_threshold": self.hub_offline_threshold_seconds,
                    },
                )
                .mappings()
                .all()
            )

        return [
            DashboardStoreSummary(
                id=row["id"],
                name=row["name"],
                region=row["region"],
                status=row["status"],
                latest_metric=(
                    DashboardMetric(
                        temperature_c=self._float_or_none(row["latest_temperature"]),
                        humidity_percent=self._float_or_none(row["latest_humidity"]),
                        measured_at=self._iso_or_none(row["latest_measured_at"]),
                    )
                    if row["latest_measured_at"] is not None
                    else None
                ),
                devices=DashboardDeviceSummary(
                    online_hub_count=row["online_hub_count"],
                    total_hub_count=row["total_hub_count"],
                    online_node_count=row["online_node_count"],
                    total_node_count=row["total_node_count"],
                ),
            )
            for row in rows
        ]

    def get_store_detail(self, store_id: str) -> Optional[DashboardStoreDetail]:
        """대시보드 매장 상세(여러 도메인 집계 조립) projection을 반환한다(없으면 None)."""
        with self.engine.connect() as conn:
            store = (
                conn.execute(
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
                )
                .mappings()
                .first()
            )

            if store is None:
                return None

            # B-b: 목록(list_store_summaries)과 동일 기준의 최신 리딩 —
            # 매장 귀속은 허브 소속 경로 (언페어 노드 리딩도 유지)
            latest_sensor = (
                conn.execute(
                    text(
                        """
                    select sr.temperature, sr.humidity, sr.measured_at
                    from sensor_readings sr
                    join nodes n on n.id = sr.node_id
                    join hubs h on h.id = n.hub_id and h.store_id = :store_id
                    where n.node_type = 'SENSOR_NODE'
                    order by sr.measured_at desc, sr.id desc
                    limit 1
                    """
                    ),
                    {"store_id": store_id},
                )
                .mappings()
                .first()
            )

            owner_rows = (
                conn.execute(
                    text(
                        """
                    select
                        m.id::text as member_id,
                        m.name,
                        m.email,
                        m.phone
                    from memberships ms
                    join members m on m.id = ms.member_id
                    where ms.store_id = :store_id
                      and ms.store_role = 'owner'
                      and ms.status = 'active'
                    order by ms.created_at asc, ms.id asc
                    """
                    ),
                    {"store_id": store_id},
                )
                .mappings()
                .all()
            )

            aircons = (
                conn.execute(
                    text(
                        """
                    select
                        id::text as id,
                        name,
                        brand,
                        protocol,
                        model,
                        status,
                        install_location
                    from aircons
                    where store_id = :store_id
                    order by name
                    """
                    ),
                    {"store_id": store_id},
                )
                .mappings()
                .all()
            )

            hubs = (
                conn.execute(
                    text(
                        """
                    select
                        id::text as id,
                        name,
                        -- BE7: lazy 오프라인 표시 (DB status 불변)
                        -- 허브는 heartbeat(5분 주기) 기준 임계로 판정
                        case
                            when status = 'ONLINE'
                                 and coalesce(last_seen_at, created_at)
                                     < now() - make_interval(secs => :hub_offline_threshold)
                                then 'OFFLINE'
                            else status
                        end as status,
                        firmware_version,
                        last_seen_at
                    from hubs
                    where store_id = :store_id
                    order by name
                    """
                    ),
                    {"store_id": store_id, "hub_offline_threshold": self.hub_offline_threshold_seconds},
                )
                .mappings()
                .all()
            )

            nodes = (
                conn.execute(
                    text(
                        """
                    select
                        n.id::text as id,
                        n.aircon_id::text as aircon_id,
                        n.hub_id::text as hub_id,
                        n.name,
                        n.node_type,
                        -- BE7: lazy 오프라인 표시 (DB status 불변)
                        case
                            when n.status = 'ONLINE'
                                 and coalesce(n.last_seen_at, n.created_at)
                                     < now() - make_interval(secs => :offline_threshold)
                                then 'OFFLINE'
                            else n.status
                        end as status,
                        n.firmware_version,
                        n.last_seen_at
                    from nodes n
                    join aircons a on a.id = n.aircon_id
                    where a.store_id = :store_id
                    order by n.node_type, n.name nulls last, n.id
                    """
                    ),
                    {"store_id": store_id, "offline_threshold": self.device_offline_threshold_seconds},
                )
                .mappings()
                .all()
            )

            policy = (
                conn.execute(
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
                )
                .mappings()
                .first()
            )

        owners = [
            DashboardStoreOwner(
                member_id=owner["member_id"],
                name=owner["name"],
                email=owner["email"],
                phone=owner["phone"],
            )
            for owner in owner_rows
        ]

        return DashboardStoreDetail(
            id=store["id"],
            name=store["name"],
            address=store["address"],
            region=store["region"],
            store_type=store["store_type"],
            status=store["status"],
            owner=owners[0] if owners else None,
            owners=owners,
            latest_metric=(
                DashboardMetric(
                    temperature_c=self._float_or_none(latest_sensor["temperature"]),
                    humidity_percent=self._float_or_none(latest_sensor["humidity"]),
                    measured_at=self._iso_or_none(latest_sensor["measured_at"]),
                )
                if latest_sensor is not None
                else None
            ),
            aircons=[
                DashboardAircon(
                    id=row["id"],
                    name=row["name"],
                    brand=row["brand"],
                    protocol=row["protocol"],
                    status=row["status"],
                    model=row["model"],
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
                # '매장 없음'을 반환값(None)에 실으면 호출자마다 디코딩 가드가 필요해지고,
                # 소비처가 그 신호를 서로 다르게(에러/무시) 다뤄 계약이 흐려진다. 여기서 확정한다.
                raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)

            rows = (
                conn.execute(
                    text(
                        """
                    select
                        dc.id::text as id,
                        dc.command_type,
                        dc.source,
                        -- lazy EXPIRED 표시 — DB UPDATE 없음, 늦은 ACK 도착 시 ACKED로 자연 복귀
                        case
                            when dc.status in ('PENDING', 'SENT')
                                 and dc.expires_at is not null
                                 and dc.expires_at < now()
                                then 'EXPIRED'
                            else dc.status
                        end as status,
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
                )
                .mappings()
                .all()
            )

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

    def get_dashboard_savings_estimate_inputs(
        self,
        store_id: str,
        period: str,
    ) -> Optional[DashboardSavingsEstimateInputs]:
        if period != "today":
            return None

        with self.engine.connect() as conn:
            store_exists = conn.execute(
                text("select exists(select 1 from stores where id = :store_id)"),
                {"store_id": store_id},
            ).scalar_one()

            if not store_exists:
                # '매장 없음'을 반환값(None)에 실으면 호출자마다 디코딩 가드가 필요해지고,
                # 소비처가 그 신호를 서로 다르게(에러/무시) 다뤄 계약이 흐려진다. 여기서 확정한다.
                raise AppException(DashboardErrorCode.DASHBOARD_STORE_NOT_FOUND)

            active_ac_count = conn.execute(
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
                conn.execute(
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

        return DashboardSavingsEstimateInputs(
            active_ac_count=active_ac_count,
            candidates=[
                DashboardSavingsCandidate(
                    aircon_id=row["aircon_id"],
                    decided_action=row["decided_action"],
                    avoided_runtime_min=row["avoided_runtime_min"],
                    rated_kw=self._float_or_none(row["rated_kw"]),
                )
                for row in rows
            ],
        )

    def get_dashboard_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> Optional[DashboardManualControlTarget]:
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    select
                        a.id::text as aircon_id,
                        h.id::text as hub_id,
                        n.id::text as ir_node_id,
                        h.mac_address as hub_mac,
                        n.mac_address as ir_node_mac
                    from aircons a
                    join nodes n on n.aircon_id = a.id
                    join hubs h on h.id = n.hub_id
                    where a.id = :aircon_id
                      and a.store_id = :store_id
                      and a.status = 'ACTIVE'
                      and n.node_type = 'IR_NODE'
                      and n.status in ('ONLINE', 'PROVISIONING')
                      and h.status in ('ONLINE', 'PROVISIONING')
                    order by
                        case n.status when 'ONLINE' then 0 else 1 end,
                        case h.status when 'ONLINE' then 0 else 1 end,
                        n.created_at asc
                    limit 1
                    """
                    ),
                    {"store_id": store_id, "aircon_id": aircon_id},
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        return DashboardManualControlTarget(
            aircon_id=row["aircon_id"],
            hub_id=row["hub_id"],
            ir_node_id=row["ir_node_id"],
            hub_mac=row["hub_mac"],
            ir_node_mac=row["ir_node_mac"],
        )

    def create_dashboard_manual_control_records(
        self,
        store_id: str,
        aircon_id: str,
        member_id: str,
        payload: dict,
    ) -> DashboardManualControlRecords:
        target = self.get_dashboard_manual_control_target(store_id, aircon_id)
        if target is None:
            from app.common.error import AppException, DashboardErrorCode

            raise AppException(DashboardErrorCode.DASHBOARD_AIRCON_NOT_FOUND)

        control_request_id = uuid7()
        command_id = uuid7()
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    insert into dashboard_ac_control_requests (
                        id, store_id, aircon_id, member_id, payload
                    )
                    values (
                        :id, :store_id, :aircon_id, :member_id, :payload
                    )
                    """
                ).bindparams(bindparam("payload", type_=postgresql.JSONB)),
                {
                    "id": control_request_id,
                    "store_id": store_id,
                    "aircon_id": aircon_id,
                    "member_id": member_id,
                    "payload": payload,
                },
            )
            conn.execute(
                text(
                    """
                    insert into device_commands (
                        id, aircon_id, node_id, hub_id, member_id,
                        command_type, payload, source, status, expires_at
                    )
                    values (
                        :id, :aircon_id, :node_id, :hub_id, :member_id,
                        'IR_SEND', :payload, 'MANUAL', 'PENDING',
                        now() + make_interval(secs => :ack_ttl_seconds)
                    )
                    """
                ).bindparams(bindparam("payload", type_=postgresql.JSONB)),
                {
                    "id": command_id,
                    "aircon_id": aircon_id,
                    "node_id": target.ir_node_id,
                    "hub_id": target.hub_id,
                    "member_id": member_id,
                    "payload": payload,
                    "ack_ttl_seconds": self.command_ack_ttl_seconds,
                },
            )

        return DashboardManualControlRecords(
            control_request_id=str(control_request_id),
            command_id=str(command_id),
        )

    def record_rule_device_command(
        self,
        cmd_id: int,
        aircon_id,
        node_id,
        hub_id,
        payload: dict,
    ) -> None:
        """규칙 자동제어 IR 명령을 device_commands에 기록 — 대시보드 명령뷰 가시성용.

        source='SYSTEM'(AUTO는 decision_id 필수라 회피). payload에 mqtt_cmd_id를 심어
        update_device_command_ack(hub mac + payload->>'mqtt_cmd_id')가 매칭되게 한다.
        관측용 best-effort — 실패해도 제어에는 영향 없다(호출처에서 예외 격리).
        """
        full = dict(payload)
        full["mqtt_cmd_id"] = cmd_id
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    insert into device_commands
                        (id, aircon_id, node_id, hub_id, command_type, payload,
                         source, status, sent_at, expires_at)
                    values
                        (gen_random_uuid(), cast(:aircon_id as uuid), cast(:node_id as uuid),
                         cast(:hub_id as uuid), 'IR_SEND', cast(:payload as jsonb),
                         'SYSTEM', 'SENT', now(), now() + make_interval(secs => :ttl))
                    """
                ),
                {
                    "aircon_id": str(aircon_id),
                    "node_id": str(node_id) if node_id is not None else None,
                    "hub_id": str(hub_id) if hub_id is not None else None,
                    "payload": json.dumps(full),
                    "ttl": self.command_ack_ttl_seconds,
                },
            )

    def mark_dashboard_device_command_failed(
        self,
        command_id: str,
        error_message: str,
    ) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    update device_commands
                    set status = 'FAILED',
                        error_message = :error_message
                    where id = :command_id
                    """
                ),
                {
                    "command_id": command_id,
                    "error_message": error_message,
                },
            )

    def mark_dashboard_device_command_sent(
        self,
        command_id: str,
        mqtt_cmd_id: int,
    ) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    """
                    update device_commands
                    set status = 'SENT',
                        sent_at = now(),
                        payload = jsonb_set(payload, '{mqtt_cmd_id}', to_jsonb(cast(:mqtt_cmd_id as integer)), true)
                    where id = :command_id
                    """
                ),
                {
                    "command_id": command_id,
                    "mqtt_cmd_id": mqtt_cmd_id,
                },
            )

    def create_comfort_feedback(
        self,
        store_id: str,
        member_id: str,
        feedback_type: str,
    ) -> ComfortFeedback:
        feedback_id = uuid7()
        with self.engine.begin() as conn:
            row = (
                conn.execute(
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
                )
                .mappings()
                .one()
            )

        return ComfortFeedback(
            id=row["id"],
            store_id=row["store_id"],
            member_id=row["member_id"],
            feedback_type=row["feedback_type"],
            created_at=row["created_at"],
        )

    def get_store_settings(self, store_id: str) -> Optional[MobileSettings]:
        """매장의 모바일 설정(온도범위·영업시간)을 조회한다(없으면 None)."""
        with self.engine.connect() as conn:
            row = (
                conn.execute(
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
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        # 읽기 경로는 저장된 값을 그대로 보존한다(strict write / lenient read).
        # control_policies엔 16~30 CHECK가 없어 범위 밖 legacy 값이 있을 수 있고,
        # MobileTemperatureRange() 검증으로 감싸면 조회가 500난다. 헬퍼가 finite 값은
        # model_construct로 validator를 우회해 보존하고, 비유한(NaN/inf) 쓰레기만
        # None으로 차단한다. 입력 검증은 write 경로가 계속 강제한다.
        temperature_range = self._mobile_temperature_range_or_none(
            row["min_target_temp"],
            row["max_target_temp"],
            context="get_store_settings",
        )

        # MobileSettings()는 중첩된 temperature_range를 재검증하므로(model_construct로 만든
        # 인스턴스도 부모 생성 시 다시 validator를 탄다) 부모도 model_construct로 조립해
        # 저장값을 보존한다.
        return MobileSettings.model_construct(
            temperature_range=temperature_range,
            business_hours=row["business_hours"],
        )

    def update_store_temperature_range(
        self,
        store_id: str,
        min_c: float,
        max_c: float,
    ) -> Optional[MobileTemperatureRange]:
        """매장 대표 제어정책의 목표 온도범위를 갱신하고 반영된 값을 반환한다(대상 없으면 None)."""
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    update control_policies
                    set
                        min_target_temp = :min_c,
                        max_target_temp = :max_c,
                        default_target_temp = greatest(:min_c, least(default_target_temp, :max_c)),
                        updated_at = now()
                    where store_id = :store_id
                      and aircon_id is null
                      and status = 'ACTIVE'
                    returning min_target_temp, max_target_temp
                    """
                    ),
                    {"store_id": store_id, "min_c": min_c, "max_c": max_c},
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        # RETURNING으로 되읽은 DB 값 반환도 읽기 경로다. 입력값은 usecase(:19)에서
        # 이미 MobileTemperatureRange()로 검증됐으므로 여기선 저장값을 validator로
        # 다시 안 터뜨리고 그대로 보존한다. finite 값은 model_construct로 보존하고,
        # 비유한 값(방어)만 None으로 차단한다.
        return self._mobile_temperature_range_or_none(
            row["min_target_temp"],
            row["max_target_temp"],
            context="update_store_temperature_range",
        )

    def update_store_business_hours(
        self,
        store_id: str,
        business_hours: dict,
    ) -> Optional[dict]:
        """매장 영업시간(JSONB)을 교체하고 저장된 값을 반환한다(대상 없으면 None)."""
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    update stores
                    set
                        business_hours = :business_hours,
                        updated_at = now()
                    where id = :store_id
                    returning business_hours
                    """
                    ).bindparams(bindparam("business_hours", type_=postgresql.JSONB)),
                    {"store_id": store_id, "business_hours": business_hours},
                )
                .mappings()
                .first()
            )

        if row is None:
            return None
        return row["business_hours"] or self._empty_business_hours()

    def list_mobile_recent_event_sources(self, store_id: str) -> list[MobileRecentEventSource]:
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        """
                    select
                        'comfort_feedback' as source_type,
                        cf.id::text as source_id,
                        cf.created_at as created_at,
                        cf.feedback_type as feedback_type,
                        null::text as command_type,
                        null::text as command_status,
                        null::text as command_source,
                        null::text as decision_id,
                        '{}'::jsonb as payload,
                        null::text as location
                    from comfort_feedback cf
                    where cf.store_id = :store_id

                    union all

                    select
                        'device_commands' as source_type,
                        dc.id::text as source_id,
                        coalesce(dc.acked_at, dc.created_at) as created_at,
                        null::text as feedback_type,
                        dc.command_type as command_type,
                        dc.status as command_status,
                        dc.source as command_source,
                        dc.decision_id::text as decision_id,
                        dc.payload as payload,
                        coalesce(direct_aircon.install_location, direct_aircon.name, target_node.install_location, target_node.name) as location
                    from device_commands dc
                    left join aircons direct_aircon on direct_aircon.id = dc.aircon_id
                    left join nodes target_node on target_node.id = dc.node_id
                    left join aircons node_aircon on node_aircon.id = target_node.aircon_id
                    left join control_decisions decision on decision.id = dc.decision_id
                    where direct_aircon.store_id = :store_id
                       or node_aircon.store_id = :store_id
                       or decision.store_id = :store_id
                    order by created_at desc
                    limit :limit
                    """
                    ),
                    {"store_id": store_id, "limit": 500},
                )
                .mappings()
                .all()
            )

        return [
            MobileRecentEventSource(
                source_type=row["source_type"],
                source_id=row["source_id"],
                created_at=row["created_at"],
                feedback_type=row["feedback_type"],
                command_type=row["command_type"],
                command_status=row["command_status"],
                command_source=row["command_source"],
                decision_id=row["decision_id"],
                payload=row["payload"] or {},
                location=row["location"],
            )
            for row in rows
        ]

    def get_store_status_snapshot(self, store_id: str) -> Optional[MobileHomeSnapshot]:
        """모바일 홈용 매장 현황 스냅샷(정책·센서·제어 상태 집계)을 반환한다(없으면 None)."""
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    select
                        s.id::text as store_id,
                        s.name as store_name,
                        s.status as store_status,
                        cp.id is not null as active_policy_exists,
                        cp.min_target_temp,
                        cp.max_target_temp,
                        latest_sensor.temperature as latest_temperature_c,
                        latest_sensor.humidity as latest_humidity_percent,
                        latest_sensor.measured_at as latest_sensor_seen_at,
                        latest_pause.created_at as pause_reflected_at,
                        latest_command.last_applied_at,
                        coalesce(ac_stats.ac_count, s.aircon_count, 0) as ac_count,
                        savings.rated_power_kw,
                        savings.avoided_runtime_min
                    from stores s
                    left join control_policies cp
                      on cp.store_id = s.id
                     and cp.aircon_id is null
                     and cp.status = 'ACTIVE'
                    left join lateral (
                        select
                            sr.temperature,
                            sr.humidity,
                            sr.measured_at
                        from sensor_readings sr
                        join nodes n on n.id = sr.node_id
                        -- B-a: 매장 귀속은 허브 소속 기준 (언페어 노드 리딩 유지)
                        join hubs nh on nh.id = n.hub_id and nh.store_id = s.id
                        where n.node_type = 'SENSOR_NODE'
                        order by sr.measured_at desc, sr.id desc
                        limit 1
                    ) latest_sensor on true
                    left join lateral (
                        select cf.created_at
                        from comfort_feedback cf
                        where cf.store_id = s.id
                          and cf.feedback_type = 'PAUSE_AUTOMATION'
                          and cf.created_at >= now() - interval '30 minutes'
                        order by cf.created_at desc, cf.id desc
                        limit 1
                    ) latest_pause on true
                    left join lateral (
                        select coalesce(dc.acked_at, dc.created_at) as last_applied_at
                        from device_commands dc
                        left join aircons direct_aircon on direct_aircon.id = dc.aircon_id
                        left join nodes target_node on target_node.id = dc.node_id
                        left join aircons node_aircon on node_aircon.id = target_node.aircon_id
                        left join control_decisions decision on decision.id = dc.decision_id
                        where dc.status = 'ACKED'
                          and (
                            direct_aircon.store_id = s.id
                            or node_aircon.store_id = s.id
                            or decision.store_id = s.id
                          )
                        order by coalesce(dc.acked_at, dc.created_at) desc, dc.id desc
                        limit 1
                    ) latest_command on true
	                    left join lateral (
	                        select count(*)::integer as ac_count
                        from aircons a
                        where a.store_id = s.id
                          and a.status = 'ACTIVE'
	                    ) ac_stats on true
	                    left join lateral (
	                        select
	                            sum(a.rated_kw)::numeric as rated_power_kw,
	                            sum((cd.reasoning->>'avoided_runtime_min')::int)::integer as avoided_runtime_min
	                        from control_decisions cd
	                        join aircons a on a.id = cd.aircon_id
	                        where cd.store_id = s.id
	                          and cd.command_issued = true
	                          and cd.decided_action in ('COOL_OFF', 'FAN_ONLY')
	                          and cd.reasoning->>'avoided_runtime_min' ~ '^[0-9]+$'
	                          and a.rated_kw is not null
	                          and exists (
	                              select 1
	                              from device_commands dc
	                              where dc.decision_id = cd.id
	                                and dc.status = 'ACKED'
	                          )
	                          and cd.cycle_at >= date_trunc('day', now())
	                          and cd.cycle_at < date_trunc('day', now()) + interval '1 day'
	                    ) savings on true
	                    where s.id = :store_id
                    limit 1
                    """
                    ),
                    {"store_id": store_id},
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        return MobileHomeSnapshot(
            store_id=row["store_id"],
            store_name=row["store_name"],
            store_status=row["store_status"],
            active_policy_exists=bool(row["active_policy_exists"]),
            policy_min_c=self._float_or_none(row["min_target_temp"]),
            policy_max_c=self._float_or_none(row["max_target_temp"]),
            latest_temperature_c=self._float_or_none(row["latest_temperature_c"]),
            latest_humidity_percent=self._float_or_none(row["latest_humidity_percent"]),
            latest_sensor_seen_at=row["latest_sensor_seen_at"],
            pause_reflected_at=row["pause_reflected_at"],
            last_applied_at=row["last_applied_at"],
            ac_count=int(row["ac_count"] or 0),
            rated_power_kw=self._float_or_none(row["rated_power_kw"]),
            avoided_runtime_min=row["avoided_runtime_min"],
        )

    def list_store_zone_snapshots(self, store_id: str) -> list[MobileHomeZoneSnapshot]:
        """TG-193: 매장 ACTIVE 에어컨별(zone) 최신 센서 스냅샷.

        zone 귀속은 nodes.aircon_id 페어링 기준(SENSOR_NODE) — 언페어 노드(aircon_id null)의
        리딩은 제외된다(매장 대표 sensor_status의 허브 귀속(B-a)과 의도된 차이).
        중복 SENSOR_NODE(OFFLINE 교체 등)가 있어도 LATERAL limit 1로 최신 리딩 1개만 잡는다.
        리딩 없는 에어컨도 포함(latest_* None). 정렬은 이름 → 생성순으로 일관되게.
        """
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        """
                    select
                        a.id::text as aircon_id,
                        a.name as aircon_name,
                        latest.temperature as latest_temperature_c,
                        latest.humidity as latest_humidity_percent,
                        latest.measured_at as latest_sensor_seen_at
                    from aircons a
                    left join lateral (
                        select
                            sr.temperature,
                            sr.humidity,
                            sr.measured_at
                        from sensor_readings sr
                        join nodes n on n.id = sr.node_id
                        where n.aircon_id = a.id
                          and n.node_type = 'SENSOR_NODE'
                        order by sr.measured_at desc, sr.id desc
                        limit 1
                    ) latest on true
                    where a.store_id = cast(:store_id as uuid)
                      and a.status = 'ACTIVE'
                    order by a.name asc, a.created_at asc, a.id asc
                    """
                    ),
                    {"store_id": store_id},
                )
                .mappings()
                .all()
            )

        return [
            MobileHomeZoneSnapshot(
                aircon_id=row["aircon_id"],
                aircon_name=row["aircon_name"],
                latest_temperature_c=self._float_or_none(row["latest_temperature_c"]),
                latest_humidity_percent=self._float_or_none(row["latest_humidity_percent"]),
                latest_sensor_seen_at=row["latest_sensor_seen_at"],
            )
            for row in rows
        ]

    # ── 스케줄 / 제어 상태 ────────────────────────────────────────────────

    def get_store_schedule(self, store_id: str) -> Optional[StoreSchedule]:
        """stores.schedule JSONB 조회 → StoreSchedule 반환.
        매장 없음 → None. 깨진 JSONB → ValidationError 잡아 StoreSchedule() 강하 + 에러 로그.
        """
        with self.engine.connect() as conn:
            row = (
                conn.execute(
                    text("SELECT schedule FROM stores WHERE id = cast(:store_id as uuid)"),
                    {"store_id": store_id},
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        raw = row["schedule"]
        if raw is None:
            _logger.error(
                "get_store_schedule: store %s schedule is null — safe fallback StoreSchedule()",
                store_id,
            )
            return StoreSchedule()

        try:
            data = raw if isinstance(raw, dict) else json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError(
                    f"get_store_schedule: schedule JSONB가 dict가 아님 (type={type(data).__name__})"
                )
            return StoreSchedule.model_validate(data)
        except Exception as exc:
            _logger.error(
                "get_store_schedule: store %s — 파싱 실패, safe fallback StoreSchedule(). err=%s",
                store_id,
                exc,
            )
            return StoreSchedule()

    def save_store_schedule(
        self,
        store_id: str,
        schedule: StoreSchedule,
    ) -> Optional[StoreSchedule]:
        """stores.schedule 전체 교체. 매장 없으면 None 반환."""
        # FIXME(정본 통일): 제어가 읽는 영업시간 정본이 이 컬럼인데, 여기로 쓰는 경로가
        #   PUT /dashboard/stores/{id}/schedule 하나뿐이고 그건 플랫폼 관리자 전용이다
        #   (dashboard_router.save_store_schedule — Security(get_dashboard_admin_session)).
        #   사장님이 모바일에서 바꾼 영업시간은 stores.business_hours에 따로 쌓이고
        #   (UpdateStoreBusinessHoursUsecase), 그걸 이 컬럼으로 옮겨오는 코드는 0건이다.
        #   그래서 (1) 사장님은 제어용 영업시간을 바꿀 수단이 없고, (2) create_store가
        #   schedule을 안 넣어 대부분의 매장이 server_default(operating.hours: [] =
        #   영업 구간 0개)로 만들어진 뒤 아무도 이 함수를 부르지 않아 그대로 남는다.
        #   지금 조용한 이유 — 자동제어 루프가 코드에서 삭제돼(TG-222, app/main.py) 이 값을
        #   주기적으로 읽는 쪽이 없다. 남은 유일한 독자는 관리자 전용 setpoint 오버라이드
        #   생성 가드뿐이다(ManageOverrideUsecase.create → resolve_schedule_state, hours가
        #   비면 occupied=False라 422 OVERRIDE_OUTSIDE_BUSINESS_HOURS로 막힌다).
        #   상세: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
        #   (§14 비범위 — 별도 PR)
        schedule_dict = json.loads(schedule.model_dump_json())
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    text(
                        """
                    UPDATE stores
                    SET schedule = cast(:schedule as jsonb), updated_at = now()
                    WHERE id = cast(:store_id as uuid)
                    RETURNING schedule
                    """
                    ).bindparams(bindparam("schedule", type_=postgresql.JSONB)),
                    {"store_id": store_id, "schedule": schedule_dict},
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        raw = row["schedule"]
        data = raw if isinstance(raw, dict) else json.loads(raw)
        try:
            return StoreSchedule.model_validate(data)
        except ValidationError as exc:
            _logger.error(
                "save_store_schedule: post-write validate failed for store %s: %s",
                store_id,
                exc,
            )
            return schedule

    def get_store_zone_temperatures(self, store_id: str) -> list[dict[str, Any]]:
        """매장 에어컨별 최신 센서 온도 반환. [{"name": str, "temp": float}, ...]."""
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    text(
                        """
                    SELECT DISTINCT ON (a.id)
                        a.name AS aircon_name,
                        sr.temperature AS temp
                    FROM sensor_readings sr
                    JOIN nodes n ON n.id = sr.node_id AND n.node_type = 'SENSOR_NODE'
                    JOIN aircons a ON a.id = n.aircon_id
                        AND a.store_id = cast(:store_id as uuid)
                    ORDER BY a.id, sr.measured_at DESC, sr.id DESC
                    """
                    ),
                    {"store_id": store_id},
                )
                .mappings()
                .all()
            )

        result = []
        for row in rows:
            temp = self._float_or_none(row["temp"])
            if temp is not None:
                result.append({"name": row["aircon_name"], "temp": temp})
        return result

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
    def _mobile_temperature_range_or_none(
        min_raw: object,
        max_raw: object,
        *,
        context: str,
    ) -> Optional[MobileTemperatureRange]:
        """DB 저장 온도값을 읽기 경로용 MobileTemperatureRange로 변환.

        strict write / lenient read 원칙: finite 값은 범위 밖(legacy 10·40 등)이라도
        model_construct로 validator를 우회해 저장값을 왜곡 없이 그대로 보존한다.

        단, 비유한(NaN·inf·-inf) 값은 DB CHECK(min ≤ default ≤ max 순서만 검사)를
        통과해 저장될 수 있는데, 보존해봤자 JSONResponse 직렬화에서
        `Out of range float values are not JSON compliant`로 500을 유발하는 쓰레기다.
        보존 의미가 없으므로 repo 경계에서 정책 없음(None)으로 차단하고 에러 로그를 남긴다.
        """
        min_c = PostgresRepository._float_or_none(min_raw)
        max_c = PostgresRepository._float_or_none(max_raw)
        if min_c is None or max_c is None:
            return None
        if not (math.isfinite(min_c) and math.isfinite(max_c)):
            _logger.error(
                "%s: 비유한 온도값 감지 (min_c=%r, max_c=%r) → 정책 없음(None) 취급",
                context,
                min_c,
                max_c,
            )
            return None
        return MobileTemperatureRange.model_construct(min_c=min_c, max_c=max_c)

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
