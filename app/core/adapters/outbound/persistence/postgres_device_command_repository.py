from __future__ import annotations

from typing import Optional

from sqlalchemy import bindparam, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import Engine
from uuid6 import uuid7

from app.common.error import AppException, DashboardErrorCode
from app.core.adapters.outbound.persistence.row_converters import _iso_or_none
from app.core.ports.contracts.dashboard import (
    CommandLogView,
    ManualControlRecordsView,
    ManualControlTargetView,
)
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository


class PostgresDeviceCommandRepository(DeviceCommandRepository):
    def __init__(
        self,
        engine: Engine,
        command_ack_ttl_seconds: int = 30,
    ):
        self.engine = engine
        # 수동 제어 명령 ACK 대기 TTL — INSERT 시 expires_at = now() + TTL 기록
        self.command_ack_ttl_seconds = command_ack_ttl_seconds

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

    def list_dashboard_command_logs(
        self,
        store_id: str,
        limit: int = 50,
        cursor: str | None = None,
    ) -> Optional[list[CommandLogView]]:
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
            CommandLogView(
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

    def get_dashboard_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> Optional[ManualControlTargetView]:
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

        return ManualControlTargetView(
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
    ) -> ManualControlRecordsView:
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

        return ManualControlRecordsView(
            control_request_id=str(control_request_id),
            command_id=str(command_id),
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
