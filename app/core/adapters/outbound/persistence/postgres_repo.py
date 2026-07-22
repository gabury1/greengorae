from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from typing import Any, Optional

from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import RowMapping
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.persistence.row_converters import (
    _float,
    _float_or_none,
    _iso_or_none,
    _to_utc,
)
from app.core.ports.models import SensorReport
from app.core.domain.models import (
    CommandLog,
    ComfortFeedback,
    DashboardCommandLog,
    DashboardManualControlRecords,
    DashboardManualControlTarget,
    DashboardSavingsCandidate,
    DashboardSavingsEstimateInputs,
    DashboardSensorReadingLog,
    MobileRecentEventSource,
    SensorReportRecord,
)
from app.core.ports.repositories.repository import SensorRepository

_logger = logging.getLogger(__name__)


class PostgresRepository(SensorRepository):
    def __init__(
        self,
        database_url: str,
        command_ack_ttl_seconds: int = 30,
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
                created_at=_iso_or_none(row["created_at"]),
                acked_at=_iso_or_none(row["acked_at"]),
            )
            for row in rows
        ]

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
                sent_at=_iso_or_none(row["sent_at"]),
                acked_at=_iso_or_none(row["acked_at"]),
                failure_reason=row["failure_reason"],
                created_at=_iso_or_none(row["created_at"]) or "",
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
                temperature_c=_float(row["temperature"]),
                humidity_percent=_float_or_none(row["humidity"]),
                measured_at=_iso_or_none(row["measured_at"]) or "",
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
                    rated_kw=_float_or_none(row["rated_kw"]),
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
            temp = _float_or_none(row["temp"])
            if temp is not None:
                result.append({"name": row["aircon_name"], "temp": temp})
        return result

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
