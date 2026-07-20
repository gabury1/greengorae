#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Outbound(driven)   [폴더: adapters/outbound/persistence]
# 왜 이 레이어인가: DeviceRepository 포트(계약)를 Postgres/SQLAlchemy로 '구현'한다.
#   허브·노드·에어컨의 upsert/조회/삭제를 raw SQL(text())로 실제 DB에 수행하고,
#   RowMapping을 도메인 모델(Hub/Node/Aircon, AirconWithNodes/HubWithNodes)로 조립해
#   반환한다. 즉 애플리케이션이 포트 뒤에서 부르는 "안→바깥으로 나가는 문".
# 의존 규칙: 바깥→안만 허용. 어댑터는 ports·domain을 import해도 되지만,
#   application(유스케이스)이나 inbound 어댑터를 역참조하면 안 된다.
# 경계 점검: ✅ import가 ports(device_repository)·domain(models.device/composite)·
#   common(error)·인프라(sqlalchemy)뿐 — 애플리케이션/인바운드 역참조 없음.
#   포트를 상속(DeviceRepository)해 계약을 만족하고, SQLAlchemy IntegrityError를
#   경계에서 AppException(도메인 에러)으로 변환(L222-230, 258-264)해 인프라 예외가
#   안쪽으로 새지 않게 막는다 — outbound 어댑터의 정석.
#═══════════════════════════════════════════════════════
"""DeviceRepository 포트의 Postgres 구현 어댑터.

목적: 그린고래 매장의 IoT 장비 인벤토리(허브·노드·에어컨)를 Postgres에 영속화/조회한다.
핵심 책임:
  - upsert_hub/upsert_node: heartbeat·센서 리포트 수신 시 장비 등록 및 last_seen 갱신.
  - 에어컨 CRUD 및 노드↔에어컨 매핑, 매장별 조회(포트 계약 이행).
  - DB의 raw status를 '_display_status'로 lazy 오프라인 판정해 도메인 모델로 조립.
주요 협력자:
  - 포트: app.core.ports.device_repository.DeviceRepository (이 클래스가 구현).
  - 도메인: models.device(Aircon/Hub/Node), models.composite(AirconWithNodes/HubWithNodes).
  - 인프라: SQLAlchemy Engine(주입), Postgres. 에러는 app.common.error로 변환.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.engine import Engine, RowMapping
from sqlalchemy.exc import IntegrityError

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.device_repository import DeviceRepository
from app.core.domain.models.device import Aircon, Hub, Node
from app.core.domain.models.composite import AirconWithNodes, HubWithNodes


class PostgresDeviceRepository(DeviceRepository):
    def __init__(
        self,
        engine: Engine,
        offline_threshold_seconds: int = 90,
        hub_offline_threshold_seconds: int = 900,
    ):
        self.engine = engine
        # 노드 오프라인 판정 임계 — 실펌웨어 센서 리포트 주기 30s×3
        self.offline_threshold_seconds = offline_threshold_seconds
        # 허브 오프라인 판정 임계 — heartbeat(hub_status) 주기 5분×3.
        # QoS0 heartbeat 1회 유실에 OFFLINE 깜빡임이 없도록 최소 2주기+여유.
        self.hub_offline_threshold_seconds = hub_offline_threshold_seconds

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _display_status(self, status: str, last_seen_at, created_at, threshold_seconds: int) -> str:
        """lazy 오프라인 표시 — ONLINE인데 last_seen이 임계보다 오래되면 OFFLINE.

        임계는 장비 종류별로 다르다 (호출부 _hub/_node가 각자 주입):
          노드 = 센서 리포트 주기 기준(기본 90s), 허브 = heartbeat 주기 기준(기본 900s).
        DB status는 건드리지 않는다 (다음 리포트 도착 시 자연 복귀).
        last_seen_at이 null인 갓 등록 장비는 created_at 기준으로 판정한다.
        PROVISIONING(연결 전)·OFFLINE은 그대로 둔다.
        """
        if status != "ONLINE":
            return status
        reference = last_seen_at or created_at
        if reference is None:
            return status
        # naive datetime은 UTC로 간주 — DB에서 tz 정보 없이 온 값을 aware와 비교 가능하게.
        if reference.tzinfo is None:
            reference = reference.replace(tzinfo=timezone.utc)
        threshold = datetime.now(timezone.utc) - timedelta(seconds=threshold_seconds)
        if reference < threshold:
            return "OFFLINE"
        return status

    def _hub(self, row: RowMapping) -> Hub:
        return Hub(
            id=row["id"],
            store_id=row["store_id"],
            name=row["name"],
            mac_address=row["mac_address"],
            firmware_version=row["firmware_version"],
            ip_address=row["ip_address"],
            status=self._display_status(
                row["status"], row["last_seen_at"], row["created_at"],
                self.hub_offline_threshold_seconds,
            ),
            node_count=row.get("node_count", 0) or 0,  # 목록·단건·미등록·upsert에서 채워진다
            last_seen_at=row["last_seen_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    def _node(self, row: RowMapping) -> Node:
        return Node(
            id=row["id"],
            aircon_id=row["aircon_id"],
            hub_id=row["hub_id"],
            name=row["name"],
            mac_address=row["mac_address"],
            node_type=row["node_type"],
            firmware_version=row["firmware_version"],
            install_location=row["install_location"],
            install_note=row["install_note"],
            # TG-159: 마이그 전 코드 경로(컬럼 부재)·NULL 방어 → 0.0 폴백
            setpoint_offset=float(row.get("setpoint_offset", 0.0) or 0.0),
            status=self._display_status(
                row["status"], row["last_seen_at"], row["created_at"],
                self.offline_threshold_seconds,
            ),
            last_seen_at=row["last_seen_at"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    @staticmethod
    def _aircon(row: RowMapping) -> Aircon:
        return Aircon(
            id=row["id"],
            store_id=row["store_id"],
            name=row["name"],
            brand=row["brand"],
            protocol=row["protocol"],
            model=row["model"],
            rated_kw=row["rated_kw"],
            install_location=row["install_location"],
            status=row["status"],
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )

    # ------------------------------------------------------------------ #
    # Upsert                                                               #
    # ------------------------------------------------------------------ #

    def upsert_hub(self, mac_address: str, name: str, firmware_version: str) -> Hub:
        # 주의: ON CONFLICT가 heartbeat/센서 수신마다 status를 무조건
        # 'ONLINE'으로 리셋한다. 향후 수동 비활성 상태(DISABLED 등)를
        # 도입하면 이 갱신에 WHERE 가드(예: hubs.status <> 'DISABLED')가
        # 필요하다 — 안 그러면 5분 주기 heartbeat가 자동 복구시켜
        # 비활성 처리가 조용히 깨진다.
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO hubs (id, name, mac_address, firmware_version, status, last_seen_at, created_at, updated_at)
                    VALUES (gen_random_uuid(), :name, :mac_address, :firmware_version, 'ONLINE', now(), now(), now())
                    ON CONFLICT (mac_address) DO UPDATE
                        SET last_seen_at = now(),
                            status       = 'ONLINE',
                            updated_at   = now()
                    RETURNING *,
                        (SELECT count(*) FROM nodes n WHERE n.hub_id = hubs.id) AS node_count
                    """
                ),
                {
                    "name": name,
                    "mac_address": mac_address,
                    "firmware_version": firmware_version,
                },
            ).mappings().first()
        return self._hub(row)

    def upsert_node(
        self, hub_id: UUID, mac_address: str, node_type: str, firmware_version: str
    ) -> Node:
        # 주의: upsert_hub와 동일 — 센서 리포트 수신마다 status를 무조건
        # 'ONLINE'으로 리셋한다. 수동 비활성 상태 도입 시 WHERE 가드 필요
        # (안 그러면 다음 리포트가 자동 복구시켜 조용히 깨짐).
        with self.engine.begin() as conn:
            row = conn.execute(
                text(
                    """
                    INSERT INTO nodes (
                        id, hub_id, mac_address, node_type, firmware_version,
                        status, last_seen_at, created_at, updated_at
                    )
                    VALUES (
                        gen_random_uuid(), :hub_id, :mac_address, :node_type, :firmware_version,
                        'ONLINE', now(), now(), now()
                    )
                    ON CONFLICT (mac_address) DO UPDATE
                        SET hub_id           = EXCLUDED.hub_id,
                            node_type        = EXCLUDED.node_type,
                            firmware_version = EXCLUDED.firmware_version,
                            last_seen_at     = now(),
                            status           = 'ONLINE',
                            updated_at       = now()
                    RETURNING *
                    """
                ),
                {
                    "hub_id": str(hub_id),
                    "mac_address": mac_address,
                    "node_type": node_type,
                    "firmware_version": firmware_version,
                },
            ).mappings().first()
        return self._node(row)

    # ------------------------------------------------------------------ #
    # Aircon CRUD                                                          #
    # ------------------------------------------------------------------ #

    def insert_aircon(
        self,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: Optional[str] = None,
        install_location: Optional[str] = None,
    ) -> Aircon:
        try:
            with self.engine.begin() as conn:
                row = conn.execute(
                    text(
                        """
                        INSERT INTO aircons (
                            id, store_id, name, brand, protocol, rated_kw,
                            model, install_location, status, created_at, updated_at
                        )
                        VALUES (
                            gen_random_uuid(), :store_id, :name, :brand, :protocol, :rated_kw,
                            :model, :install_location, 'ACTIVE', now(), now()
                        )
                        RETURNING *
                        """
                    ),
                    {
                        "store_id": str(store_id),
                        "name": name,
                        "brand": brand,
                        "protocol": protocol,
                        "rated_kw": rated_kw,
                        "model": model,
                        "install_location": install_location,
                    },
                ).mappings().first()
        except IntegrityError as exc:
            # SQLAlchemy 예외는 어댑터 경계에서 도메인 예외로 변환한다.
            # uq_aircons_store_id_name 위반만 409 — 다른 제약 위반은 그대로 전파.
            if "uq_aircons_store_id_name" in str(exc.orig):
                raise AppException(
                    DashboardErrorCode.DASHBOARD_AIRCON_NAME_TAKEN,
                    detail=f"이미 매장에서 사용 중인 에어컨 이름입니다: {name}",
                ) from exc
            raise
        return self._aircon(row)

    def update_aircon(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        # allowlist된 컬럼만 SET에 넣는다 (SQL injection / 미허용 필드 차단).
        allowed = ("name", "brand", "model", "install_location")
        set_cols = [col for col in allowed if col in fields]
        if not set_cols:
            # DTO/service에서 이미 막지만 방어적으로 현재 상태를 반환.
            existing = self.find_aircon(store_id, aircon_id)
            if existing is None:
                raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
            return existing
        # 컬럼명은 위 allowlist에서만 왔으므로 f-string 조립이 안전(값은 여전히 바인딩).
        set_clause = ", ".join(f"{col} = :{col}" for col in set_cols) + ", updated_at = now()"
        params = {
            "id": str(aircon_id),
            "store_id": str(store_id),
            **{col: fields[col] for col in set_cols},
        }
        try:
            with self.engine.begin() as conn:
                row = conn.execute(
                    text(
                        f"UPDATE aircons SET {set_clause} "
                        "WHERE id = :id AND store_id = :store_id RETURNING *"
                    ),
                    params,
                ).mappings().first()
        except IntegrityError as exc:
            if "uq_aircons_store_id_name" in str(exc.orig):
                raise AppException(
                    DashboardErrorCode.DASHBOARD_AIRCON_NAME_TAKEN,
                    detail=f"이미 매장에서 사용 중인 에어컨 이름입니다: {fields.get('name')}",
                ) from exc
            raise
        if row is None:
            # 사전검증과 UPDATE 사이에 삭제/타 매장 이관된 경우(TOCTOU) — 500 대신 404.
            # WHERE에 store_id까지 걸려있어 소유권 경계가 원자적으로 보장된다.
            raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
        return self._aircon(row)

    def delete_aircon(self, aircon_id: UUID) -> bool:
        """에어컨 hard delete.

        합의된 의미론(docs/api/dashboard-api.md): 노드 해제 후 레코드 hard delete.
        FK(NO ACTION)가 걸린 제어 흔적(명령/판단/제어요청/정책)을 같은 트랜잭션에서
        먼저 정리해야 한다 — 안 하면 명령 이력이 생긴 에어컨은 FK 위반으로 500.
        """
        params = {"id": str(aircon_id)}
        with self.engine.begin() as conn:
            # 삭제 순서가 곧 FK 의존 순서 — 자식(commands)→판단→요청→정책→부모(aircons).
            # device_commands는 aircon_id 직접 참조 + decision 경유 참조 둘 다 끊어야 한다.
            conn.execute(
                text(
                    """
                    DELETE FROM device_commands
                    WHERE aircon_id = :id
                       OR decision_id IN (SELECT id FROM control_decisions WHERE aircon_id = :id)
                    """
                ),
                params,
            )
            conn.execute(text("DELETE FROM control_decisions WHERE aircon_id = :id"), params)
            conn.execute(text("DELETE FROM dashboard_ac_control_requests WHERE aircon_id = :id"), params)
            conn.execute(text("DELETE FROM control_policies WHERE aircon_id = :id"), params)
            result = conn.execute(text("DELETE FROM aircons WHERE id = :id"), params)
        return result.rowcount > 0

    def find_aircon(self, store_id: UUID, aircon_id: UUID) -> Optional[Aircon]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT * FROM aircons WHERE id = :id AND store_id = :store_id"),
                {"id": str(aircon_id), "store_id": str(store_id)},
            ).mappings().first()
        if row is None:
            return None
        return self._aircon(row)

    def find_aircon_by_id(self, aircon_id: UUID) -> Optional[Aircon]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT * FROM aircons WHERE id = :id"),
                {"id": str(aircon_id)},
            ).mappings().first()
        if row is None:
            return None
        return self._aircon(row)

    def find_aircons_with_nodes(self, store_id: UUID) -> list[AirconWithNodes]:
        # N+1 회피: 에어컨 목록 1쿼리 + 소속 노드 전량 1쿼리로 당겨 파이썬에서 조립.
        with self.engine.connect() as conn:
            aircon_rows = conn.execute(
                text("SELECT * FROM aircons WHERE store_id = :store_id ORDER BY created_at"),
                {"store_id": str(store_id)},
            ).mappings().all()

            if not aircon_rows:
                return []

            aircon_ids = [str(row["id"]) for row in aircon_rows]
            # 노드는 hub 경유로 store에 묶이므로 JOIN hubs로 매장 경계를 이중 확인.
            node_rows = conn.execute(
                text(
                    """
                    SELECT n.*
                    FROM nodes n
                    JOIN hubs h ON h.id = n.hub_id
                    WHERE h.store_id = :store_id
                      AND n.aircon_id = ANY(CAST(:aircon_ids AS uuid[]))
                    """
                ),
                {"store_id": str(store_id), "aircon_ids": aircon_ids},
            ).mappings().all()

        # aircon_id → {node_type: Node} マッピング
        node_map: dict[str, dict[str, Node]] = {}
        for nr in node_rows:
            aid = str(nr["aircon_id"])
            if aid not in node_map:
                node_map[aid] = {}
            node_map[aid][nr["node_type"]] = self._node(nr)

        result = []
        for ar in aircon_rows:
            aid = str(ar["id"])
            by_type = node_map.get(aid, {})
            # 에어컨 1대 = 센서노드 0/1 + IR노드 0/1 슬롯 구조로 노출.
            result.append(
                AirconWithNodes(
                    aircon=self._aircon(ar),
                    sensor_node=by_type.get("SENSOR_NODE"),
                    ir_node=by_type.get("IR_NODE"),
                )
            )
        return result

    def find_aircon_with_nodes(
        self, store_id: UUID, aircon_id: UUID
    ) -> Optional[AirconWithNodes]:
        with self.engine.connect() as conn:
            aircon_row = conn.execute(
                text("SELECT * FROM aircons WHERE id = :id AND store_id = :store_id"),
                {"id": str(aircon_id), "store_id": str(store_id)},
            ).mappings().first()

            if aircon_row is None:
                return None

            node_rows = conn.execute(
                text("SELECT * FROM nodes WHERE aircon_id = :aircon_id"),
                {"aircon_id": str(aircon_id)},
            ).mappings().all()

        by_type: dict[str, Node] = {nr["node_type"]: self._node(nr) for nr in node_rows}
        return AirconWithNodes(
            aircon=self._aircon(aircon_row),
            sensor_node=by_type.get("SENSOR_NODE"),
            ir_node=by_type.get("IR_NODE"),
        )

    # ------------------------------------------------------------------ #
    # Node                                                                 #
    # ------------------------------------------------------------------ #

    def find_node(self, node_id: UUID) -> Optional[Node]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT * FROM nodes WHERE id = :id"),
                {"id": str(node_id)},
            ).mappings().first()
        if row is None:
            return None
        return self._node(row)

    def find_node_by_aircon_and_type(
        self, aircon_id: UUID, node_type: str
    ) -> Optional[Node]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT * FROM nodes WHERE aircon_id = :aircon_id AND node_type = :node_type"
                ),
                {"aircon_id": str(aircon_id), "node_type": node_type},
            ).mappings().first()
        if row is None:
            return None
        return self._node(row)

    def update_node_aircon(self, node_id: UUID, aircon_id: Optional[UUID]) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE nodes SET aircon_id = :aircon_id, updated_at = now() WHERE id = :id"
                ),
                {
                    "id": str(node_id),
                    # aircon_id=None이면 노드 매핑 해제(NULL) — 미할당 풀로 되돌림.
                    "aircon_id": str(aircon_id) if aircon_id is not None else None,
                },
            )

    def clear_nodes_by_aircon(self, aircon_id: UUID) -> int:
        with self.engine.begin() as conn:
            result = conn.execute(
                text(
                    "UPDATE nodes SET aircon_id = NULL, updated_at = now() WHERE aircon_id = :id"
                ),
                {"id": str(aircon_id)},
            )
        return result.rowcount

    def find_unassigned_nodes(self, store_id: UUID) -> list[Node]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT n.*
                    FROM nodes n
                    JOIN hubs h ON h.id = n.hub_id
                    WHERE h.store_id = :store_id
                      AND n.aircon_id IS NULL
                    ORDER BY n.created_at
                    """
                ),
                {"store_id": str(store_id)},
            ).mappings().all()
        return [self._node(r) for r in rows]

    # ------------------------------------------------------------------ #
    # Hub                                                                  #
    # ------------------------------------------------------------------ #

    def find_hub(self, store_id: UUID, hub_id: UUID) -> Optional[Hub]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    """
                    SELECT h.*,
                           (SELECT count(*) FROM nodes n WHERE n.hub_id = h.id) AS node_count
                    FROM hubs h
                    WHERE h.id = :id AND h.store_id = :store_id
                    """
                ),
                {"id": str(hub_id), "store_id": str(store_id)},
            ).mappings().first()
        if row is None:
            return None
        return self._hub(row)

    def find_hub_by_mac(self, mac_address: str) -> Optional[Hub]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT * FROM hubs WHERE mac_address = :mac_address"),
                {"mac_address": mac_address},
            ).mappings().first()
        if row is None:
            return None
        return self._hub(row)

    def find_hub_by_id(self, hub_id: UUID) -> Optional[Hub]:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT * FROM hubs WHERE id = :id"),
                {"id": str(hub_id)},
            ).mappings().first()
        if row is None:
            return None
        return self._hub(row)

    def find_hubs_by_store(self, store_id: UUID) -> list[Hub]:
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT h.*,
                           (SELECT count(*) FROM nodes n WHERE n.hub_id = h.id) AS node_count
                    FROM hubs h
                    WHERE h.store_id = :store_id
                    ORDER BY h.created_at
                    """
                ),
                {"store_id": str(store_id)},
            ).mappings().all()
        return [self._hub(r) for r in rows]

    def find_hub_with_nodes(
        self, store_id: UUID, hub_id: UUID
    ) -> Optional[HubWithNodes]:
        with self.engine.connect() as conn:
            hub_row = conn.execute(
                text("SELECT * FROM hubs WHERE id = :id AND store_id = :store_id"),
                {"id": str(hub_id), "store_id": str(store_id)},
            ).mappings().first()

            if hub_row is None:
                return None

            node_rows = conn.execute(
                text("SELECT * FROM nodes WHERE hub_id = :hub_id ORDER BY created_at"),
                {"hub_id": str(hub_id)},
            ).mappings().all()

        return HubWithNodes(
            hub=self._hub(hub_row),
            nodes=[self._node(r) for r in node_rows],
        )

    def update_hub_store(self, hub_id: UUID, store_id: Optional[UUID]) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE hubs SET store_id = :store_id, updated_at = now() WHERE id = :id"
                ),
                {
                    "id": str(hub_id),
                    # store_id=None이면 허브를 매장에서 떼어내 미등록 풀로 되돌림.
                    "store_id": str(store_id) if store_id is not None else None,
                },
            )

    def update_hub_name(self, hub_id: UUID, name: str) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                text("UPDATE hubs SET name = :name, updated_at = now() WHERE id = :id"),
                {"id": str(hub_id), "name": name},
            )

    def find_unregistered_hubs(self) -> list[Hub]:
        # store_id IS NULL = 아직 매장에 배정 안 된 허브(온보딩 대기 풀).
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    """
                    SELECT h.*,
                           (SELECT count(*) FROM nodes n WHERE n.hub_id = h.id) AS node_count
                    FROM hubs h
                    WHERE h.store_id IS NULL
                    ORDER BY h.created_at
                    """
                ),
            ).mappings().all()
        return [self._hub(r) for r in rows]

    def clear_nodes_aircon_by_hub(self, hub_id: UUID) -> int:
        with self.engine.begin() as conn:
            result = conn.execute(
                text(
                    """
                    UPDATE nodes
                    SET aircon_id = NULL, updated_at = now()
                    WHERE hub_id = :hub_id
                      AND aircon_id IS NOT NULL
                    """
                ),
                {"hub_id": str(hub_id)},
            )
        return result.rowcount

    # ------------------------------------------------------------------ #
    # Store                                                                #
    # ------------------------------------------------------------------ #

    def store_exists(self, store_id: UUID) -> bool:
        with self.engine.connect() as conn:
            row = conn.execute(
                text("SELECT 1 FROM stores WHERE id = :id"),
                {"id": str(store_id)},
            ).first()
        return row is not None
