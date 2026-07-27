"""StoreRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from typing import Optional
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import (
    Integer,
    Numeric,
    Text,
    and_,
    exists,
    func,
    literal,
    or_,
    select,
    true,
    update,
)
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.core.adapters.outbound.persistence.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.control import (
    ControlDecisionRow,
    ControlPolicyRow,
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.orm.device import AirconRow, HubRow, NodeRow
from app.core.adapters.outbound.persistence.orm.feedback import ComfortFeedbackRow
from app.core.adapters.outbound.persistence.orm.member import MemberRow, MembershipRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.orm.telemetry import SensorReadingRow
from app.core.adapters.outbound.persistence.row_converters import (
    _float_or_none,
    _iso_or_none,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models import TemperatureRange
from app.core.domain.models.control.values.default_control_policy import (
    DEFAULT_BUSINESS_HOURS_ONLY,
    DEFAULT_MAX_TARGET_TEMP_C,
    DEFAULT_MIN_COMMAND_INTERVAL_SECONDS,
    DEFAULT_MIN_TARGET_TEMP_C,
    DEFAULT_POLICY_MODE,
    DEFAULT_POLICY_NAME,
    DEFAULT_POLICY_STATUS,
    DEFAULT_TARGET_TEMP_C,
    DEFAULT_TEMPERATURE_DEADBAND_C,
)
from app.core.domain.models.store.values.schedule import StoreSchedule
from app.core.domain.services.device.offline_status_service import OfflineStatusService
from app.core.ports.contracts.dashboard import (
    AirconView,
    DeviceSummaryView,
    HubView,
    MetricView,
    NodeView,
    PolicySummaryView,
    StoreDetailView,
    StoreOwnerView,
    StoreSummaryView,
)
from app.core.ports.contracts.store import (
    StoreSettingsView,
    StoreStatusSnapshotView,
    StoreZoneSnapshotView,
)
from app.core.ports.repositories.store_repository import StoreRepository

_logger = logging.getLogger(__name__)


class PostgresStoreRepository(StoreRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(device 저장소와 동형).

    메서드 하나 = `Session` 하나(open → commit/rollback → close). 쓰기 메서드는
    `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고, 읽기
    메서드는 `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        device_offline_threshold_seconds: int = OfflineStatusService.NODE_OFFLINE_THRESHOLD_SECONDS,
        hub_offline_threshold_seconds: int = OfflineStatusService.HUB_OFFLINE_THRESHOLD_SECONDS,
        pause_automation_window_minutes: int = 30,
    ):
        self.session_factory = session_factory
        # 오프라인 판정 임계 — 운영 튜닝용 주입값(기본값·판정 규칙은 도메인
        # OfflineStatusService 소유, device 저장소와 동형). 노드=센서 리포트 주기,
        # 허브=heartbeat 주기.
        self.device_offline_threshold_seconds = device_offline_threshold_seconds
        self.hub_offline_threshold_seconds = hub_offline_threshold_seconds
        # 자동제어 중지 요청(PAUSE_AUTOMATION)이 "최근 중지"로 반영되는 유효 창(분).
        # TEMPIO_STORE_PAUSE_AUTOMATION_WINDOW_MINUTES로 운영 조정 가능 — 기본값 30은
        # 근거 문서가 없는 채로 굳어 있던 매직넘버였다(FIXME 참조). 값 자체의 타당성은
        # 미해결이고, 여기서는 "환경변수로 뺀다"는 이미 결정된 조치만 반영한다.
        self.pause_automation_window_minutes = pause_automation_window_minutes

    def store_exists(self, store_id: UUID) -> bool:
        # 엔티티 컬럼 대신 literal(1)을 select — 존재 판정에 행 내용이 필요 없다.
        stores = StoreRow.__table__
        with self.session_factory() as session:
            row = session.execute(
                select(literal(1)).select_from(stores).where(stores.c.id == store_id).limit(1)
            ).first()
        return row is not None

    def create_store(self, name: str, store_type: str, address: str) -> str:
        """매장 행과 기본 제어정책을 한 트랜잭션으로 생성하고 새 store_id를 반환한다."""
        store_id = str(uuid7())
        stores = StoreRow.__table__
        control_policies = ControlPolicyRow.__table__
        with write_tx(self.session_factory) as session:
            session.execute(
                stores.insert().values(
                    id=store_id,
                    name=name,
                    address=address,
                    region="",
                    store_type=store_type,
                )
            )
            # 분류(M-2, store 저장소 잔여 정리): 아래는 control_policies write지만 이관하지
            # 않는다 — 매장 행과 기본 정책 행을 단일 트랜잭션으로 함께 써야 한다는 게 위
            # docstring의 계약이다. 별도 저장소로 쪼개면 두 커밋이 갈려 원자성이 깨진다.
            # M-3(delete_aircon의 control_policies FK 정리, git 4cf8284)과 같은 판단 기준 —
            # 받을 저장소가 있어도 트랜잭션 경계가 우선한다.
            # 회수(D-store): "무엇을 기본값으로 삼는가"는 업무 규칙이라 값의 정본은
            # domain/models/control/values/default_control_policy.py가 쥔다. 이 쓰기가
            # 원자적이어야 한다는 이유만으로 리포지토리가 남아 값을 참조·삽입한다.
            session.execute(
                control_policies.insert().values(
                    id=str(uuid7()),
                    store_id=store_id,
                    aircon_id=None,
                    name=DEFAULT_POLICY_NAME,
                    mode=DEFAULT_POLICY_MODE,
                    status=DEFAULT_POLICY_STATUS,
                    min_target_temp=DEFAULT_MIN_TARGET_TEMP_C,
                    max_target_temp=DEFAULT_MAX_TARGET_TEMP_C,
                    default_target_temp=DEFAULT_TARGET_TEMP_C,
                    temperature_deadband_c=DEFAULT_TEMPERATURE_DEADBAND_C,
                    min_command_interval_seconds=DEFAULT_MIN_COMMAND_INTERVAL_SECONDS,
                    business_hours_only=DEFAULT_BUSINESS_HOURS_ONLY,
                    parameters={"source": "dashboard_store_create"},
                )
            )
        return store_id

    def list_store_summaries(self) -> list[StoreSummaryView]:
        """대시보드 매장 목록용 요약(상태·온라인 집계 포함) 리스트를 반환한다."""
        # 분류(M-2): 아래 hubs·aircons·nodes·sensor_readings 조회는 남의 테이블이지만
        # 쓰기는 0 — 매장 목록의 온라인 집계·최신 리딩을 계산하기 위한 읽기 투영이다.
        stores = StoreRow.__table__
        hubs = HubRow.__table__
        aircons = AirconRow.__table__
        nodes = NodeRow.__table__
        sensor_readings = SensorReadingRow.__table__
        sn = nodes.alias("sn")
        sh = hubs.alias("sh")

        # 최신 리딩은 '매장 소속 허브의 노드' 기준 — nodes.aircon_id는 nullable이라
        # (페어링 전에도 리포트) aircon 경로면 누락이 생긴다. LATERAL(작업 C-1) —
        # 매장별 최신 센서 리딩 1건을 상관 서브쿼리로 뽑는다.
        latest_sensor = (
            select(
                sensor_readings.c.temperature,
                sensor_readings.c.humidity,
                sensor_readings.c.measured_at,
            )
            .select_from(
                sensor_readings.join(sn, sn.c.id == sensor_readings.c.node_id).join(
                    sh, sh.c.id == sn.c.hub_id
                )
            )
            .where(sh.c.store_id == stores.c.id, sn.c.node_type == "SENSOR_NODE")
            .order_by(sensor_readings.c.measured_at.desc(), sensor_readings.c.id.desc())
            .limit(1)
            .lateral("latest_sensor")
        )

        stmt = (
            select(
                stores.c.id.cast(Text).label("id"),
                stores.c.name,
                stores.c.region,
                stores.c.status,
                # BE7: ONLINE이라도 last_seen이 임계보다 오래되면 online에서 제외 (표시만)
                # 허브는 heartbeat(5분 주기) 기준 임계, 노드는 센서 리포트 기준 임계
                #
                # 잔류(질의 조건, D-store): 판정 자체(threshold 비교)는 get_store_detail처럼
                # OfflineStatusService로 옮기지 않는다 — 이건 매장 "목록" 전체에 대한
                # COUNT...FILTER 집계라, 판정을 Python으로 빼려면 전 매장의 허브·노드
                # 행을 전부 읽어와 앱에서 세야 한다(지금은 매장당 집계 두 숫자만 온다).
                # 가져오는 행 수가 매장 수 × 평균 허브/노드 수만큼 폭증한다.
                func.count(hubs.c.id.distinct())
                .filter(
                    hubs.c.status == "ONLINE",
                    func.coalesce(hubs.c.last_seen_at, hubs.c.created_at)
                    >= func.now() - func.make_interval(0, 0, 0, 0, 0, 0, self.hub_offline_threshold_seconds),
                )
                .label("online_hub_count"),
                func.count(hubs.c.id.distinct()).label("total_hub_count"),
                func.count(nodes.c.id.distinct())
                .filter(
                    nodes.c.status == "ONLINE",
                    func.coalesce(nodes.c.last_seen_at, nodes.c.created_at)
                    >= func.now()
                    - func.make_interval(0, 0, 0, 0, 0, 0, self.device_offline_threshold_seconds),
                )
                .label("online_node_count"),
                func.count(nodes.c.id.distinct()).label("total_node_count"),
                latest_sensor.c.temperature.label("latest_temperature"),
                latest_sensor.c.humidity.label("latest_humidity"),
                latest_sensor.c.measured_at.label("latest_measured_at"),
            )
            .select_from(
                stores.outerjoin(hubs, hubs.c.store_id == stores.c.id)
                .outerjoin(aircons, aircons.c.store_id == stores.c.id)
                .outerjoin(nodes, nodes.c.aircon_id == aircons.c.id)
                .outerjoin(latest_sensor, true())
            )
            .group_by(
                stores.c.id,
                stores.c.name,
                stores.c.region,
                stores.c.status,
                stores.c.created_at,
                latest_sensor.c.temperature,
                latest_sensor.c.humidity,
                latest_sensor.c.measured_at,
            )
            .order_by(stores.c.created_at.desc())
        )

        with self.session_factory() as session:
            rows = session.execute(stmt).mappings().all()

        return [
            StoreSummaryView(
                id=row["id"],
                name=row["name"],
                region=row["region"],
                status=row["status"],
                latest_metric=(
                    MetricView(
                        temperature_c=_float_or_none(row["latest_temperature"]),
                        humidity_percent=_float_or_none(row["latest_humidity"]),
                        measured_at=_iso_or_none(row["latest_measured_at"]),
                    )
                    if row["latest_measured_at"] is not None
                    else None
                ),
                devices=DeviceSummaryView(
                    online_hub_count=row["online_hub_count"],
                    total_hub_count=row["total_hub_count"],
                    online_node_count=row["online_node_count"],
                    total_node_count=row["total_node_count"],
                ),
            )
            for row in rows
        ]

    def get_store_detail(self, store_id: str) -> Optional[StoreDetailView]:
        """대시보드 매장 상세(여러 도메인 집계 조립) projection을 반환한다(없으면 None)."""
        # 분류(M-2): 아래 hubs·aircons·nodes·control_policies·members·memberships 조회는
        # 전부 읽기 전용 — 매장 상세 화면을 조립하는 읽기 투영이다(쓰기 0).
        # owner_rows(members·memberships)는 매장 소유자 연락처를 보여주기 위한 조인일 뿐,
        # 멤버십 상태 판정(마지막 owner 방어 등)은 여기서 하지 않는다 — 그 규칙은
        # postgres_admin_membership_repository.py가 소유한다.
        stores_t = StoreRow.__table__
        hubs_t = HubRow.__table__
        aircons_t = AirconRow.__table__
        nodes_t = NodeRow.__table__
        control_policies_t = ControlPolicyRow.__table__
        members_t = MemberRow.__table__
        memberships_t = MembershipRow.__table__
        sensor_readings_t = SensorReadingRow.__table__

        with self.session_factory() as session:
            store = (
                session.execute(
                    select(
                        stores_t.c.id.cast(Text).label("id"),
                        stores_t.c.name,
                        stores_t.c.address,
                        stores_t.c.region,
                        stores_t.c.store_type,
                        stores_t.c.status,
                    ).where(stores_t.c.id == store_id)
                )
                .mappings()
                .first()
            )

            if store is None:
                return None

            # B-b: 목록(list_store_summaries)과 동일 기준의 최신 리딩 —
            # 매장 귀속은 허브 소속 경로 (언페어 노드 리딩도 유지)
            latest_sensor = (
                session.execute(
                    select(
                        sensor_readings_t.c.temperature,
                        sensor_readings_t.c.humidity,
                        sensor_readings_t.c.measured_at,
                    )
                    .select_from(
                        sensor_readings_t.join(nodes_t, nodes_t.c.id == sensor_readings_t.c.node_id).join(
                            hubs_t,
                            and_(hubs_t.c.id == nodes_t.c.hub_id, hubs_t.c.store_id == store_id),
                        )
                    )
                    .where(nodes_t.c.node_type == "SENSOR_NODE")
                    .order_by(sensor_readings_t.c.measured_at.desc(), sensor_readings_t.c.id.desc())
                    .limit(1)
                )
                .mappings()
                .first()
            )

            owner_rows = (
                session.execute(
                    select(
                        members_t.c.id.cast(Text).label("member_id"),
                        members_t.c.name,
                        members_t.c.email,
                        members_t.c.phone,
                    )
                    .select_from(memberships_t.join(members_t, members_t.c.id == memberships_t.c.member_id))
                    .where(
                        memberships_t.c.store_id == store_id,
                        memberships_t.c.store_role == "owner",
                        # 회원 자신도 살아 있어야 owner 로 친다. 이 조건이 없으면 정지·탈퇴한
                        # 회원이 화면에는 owner 로 뜨는데, "마지막 owner 를 지울 수 없다" 방어
                        # (`membership_helpers._fetch_has_last_owner_conflict`)는 같은 사람을
                        # owner 로 세지 않는다 — 화면엔 있는데 시스템은 없다고 보는 상태가 된다.
                        members_t.c.status == "active",
                        members_t.c.withdrawn_at.is_(None),
                        memberships_t.c.status == "active",
                        # 회원 자신도 살아 있어야 owner 로 친다. 이 조건이 없으면 정지·탈퇴한
                        # 회원이 화면에는 owner 로 뜨는데, "마지막 owner 를 지울 수 없다" 방어
                        # (`membership_helpers._fetch_has_last_owner_conflict`)는 같은 사람을
                        # owner 로 세지 않는다 — 화면엔 있는데 시스템은 없다고 보는 상태가 된다.
                        usable_member(members_t.c),
                    )
                    .order_by(memberships_t.c.created_at.asc(), memberships_t.c.id.asc())
                )
                .mappings()
                .all()
            )

            aircons = (
                session.execute(
                    select(
                        aircons_t.c.id.cast(Text).label("id"),
                        aircons_t.c.name,
                        aircons_t.c.brand,
                        aircons_t.c.protocol,
                        aircons_t.c.model,
                        aircons_t.c.status,
                        aircons_t.c.install_location,
                    )
                    .where(aircons_t.c.store_id == store_id)
                    .order_by(aircons_t.c.name)
                )
                .mappings()
                .all()
            )

            # 회수(D-store): 오프라인 lazy 판정(BE7)은 원래 여기 CASE로 SQL에 있었다.
            # get_store_detail은 이미 매장 하나의 허브·노드만(행 수가 SQL 조건과 무관하게
            # 고정) 개별 행으로 가져오므로 — list_store_summaries의 집계 COUNT...FILTER와
            # 달리 — 판정을 밖으로 빼도 가져오는 행 수가 그대로다. 그래서 raw status·
            # created_at만 select하고, 표시용 상태는 아래에서 OfflineStatusService(선례:
            # postgres_device_repository.py의 _hub/_node)로 판정한다. DB status는 여전히
            # 불변 — 이 값은 응답 조립용 파생값일 뿐 UPDATE하지 않는다.
            hubs = (
                session.execute(
                    select(
                        hubs_t.c.id.cast(Text).label("id"),
                        hubs_t.c.name,
                        hubs_t.c.status,
                        hubs_t.c.firmware_version,
                        hubs_t.c.last_seen_at,
                        hubs_t.c.created_at,
                    )
                    .where(hubs_t.c.store_id == store_id)
                    .order_by(hubs_t.c.name)
                )
                .mappings()
                .all()
            )

            nodes = (
                session.execute(
                    select(
                        nodes_t.c.id.cast(Text).label("id"),
                        nodes_t.c.aircon_id.cast(Text).label("aircon_id"),
                        nodes_t.c.hub_id.cast(Text).label("hub_id"),
                        nodes_t.c.name,
                        nodes_t.c.node_type,
                        nodes_t.c.status,
                        nodes_t.c.firmware_version,
                        nodes_t.c.last_seen_at,
                        nodes_t.c.created_at,
                    )
                    .select_from(nodes_t.join(aircons_t, aircons_t.c.id == nodes_t.c.aircon_id))
                    .where(aircons_t.c.store_id == store_id)
                    .order_by(nodes_t.c.node_type, nodes_t.c.name.nulls_last(), nodes_t.c.id)
                )
                .mappings()
                .all()
            )

            policy = (
                session.execute(
                    select(
                        control_policies_t.c.id.cast(Text).label("id"),
                        control_policies_t.c.mode,
                        control_policies_t.c.status,
                        control_policies_t.c.min_target_temp,
                        control_policies_t.c.max_target_temp,
                        control_policies_t.c.default_target_temp,
                    )
                    .where(
                        control_policies_t.c.store_id == store_id,
                        control_policies_t.c.aircon_id.is_(None),
                        control_policies_t.c.status == "ACTIVE",
                    )
                    .order_by(control_policies_t.c.created_at.desc())
                    .limit(1)
                )
                .mappings()
                .first()
            )

        owners = [
            StoreOwnerView(
                member_id=owner["member_id"],
                name=owner["name"],
                email=owner["email"],
                phone=owner["phone"],
            )
            for owner in owner_rows
        ]

        # 오프라인 lazy 판정 기준 시각 — 앱 서버 시각(device 저장소 precedent와 동일).
        now = datetime.now(timezone.utc)

        return StoreDetailView(
            id=store["id"],
            name=store["name"],
            address=store["address"],
            region=store["region"],
            store_type=store["store_type"],
            status=store["status"],
            owner=owners[0] if owners else None,
            owners=owners,
            latest_metric=(
                MetricView(
                    temperature_c=_float_or_none(latest_sensor["temperature"]),
                    humidity_percent=_float_or_none(latest_sensor["humidity"]),
                    measured_at=_iso_or_none(latest_sensor["measured_at"]),
                )
                if latest_sensor is not None
                else None
            ),
            aircons=[
                AirconView(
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
                HubView(
                    id=row["id"],
                    name=row["name"],
                    status=OfflineStatusService.effective_status(
                        row["status"],
                        row["last_seen_at"],
                        row["created_at"],
                        now,
                        self.hub_offline_threshold_seconds,
                    ),
                    firmware_version=row["firmware_version"],
                    last_seen_at=_iso_or_none(row["last_seen_at"]),
                )
                for row in hubs
            ],
            nodes=[
                NodeView(
                    id=row["id"],
                    aircon_id=row["aircon_id"],
                    hub_id=row["hub_id"],
                    name=row["name"],
                    node_type=row["node_type"],
                    status=OfflineStatusService.effective_status(
                        row["status"],
                        row["last_seen_at"],
                        row["created_at"],
                        now,
                        self.device_offline_threshold_seconds,
                    ),
                    firmware_version=row["firmware_version"],
                    last_seen_at=_iso_or_none(row["last_seen_at"]),
                )
                for row in nodes
            ],
            control_policy=(
                PolicySummaryView(
                    id=policy["id"],
                    mode=policy["mode"],
                    status=policy["status"],
                    min_target_temp=_float_or_none(policy["min_target_temp"]),
                    max_target_temp=_float_or_none(policy["max_target_temp"]),
                    default_target_temp=_float_or_none(policy["default_target_temp"]),
                )
                if policy is not None
                else None
            ),
        )

    def get_store_settings(self, store_id: str) -> Optional[StoreSettingsView]:
        """매장의 모바일 설정(온도범위·영업시간)을 조회한다(없으면 None)."""
        # 분류(M-2): control_policies 읽기 — store_id·aircon_id IS NULL(매장 대표 정책)
        # 슬라이스만 본다. 프로덕션 경로에서 이 슬라이스를 쓰는 것은 store뿐이다
        # (create_store가 생성하고 update_store_temperature_range가 갱신한다) —
        # 남의 몫이 아니라 매장 설정 자체다.
        # ※ dev_seed.py 도 같은 슬라이스를 upsert 하지만 그 파일은 첫 줄부터
        #   「DEVELOPMENT TEST ONLY · 프로덕션 배포 전 제거 대상」이라 셈에서 뺀다.
        stores = StoreRow.__table__
        control_policies = ControlPolicyRow.__table__
        with self.session_factory() as session:
            row = (
                session.execute(
                    select(
                        stores.c.business_hours,
                        control_policies.c.min_target_temp,
                        control_policies.c.max_target_temp,
                    )
                    .select_from(
                        stores.outerjoin(
                            control_policies,
                            and_(
                                control_policies.c.store_id == stores.c.id,
                                control_policies.c.aircon_id.is_(None),
                                control_policies.c.status == "ACTIVE",
                            ),
                        )
                    )
                    .where(stores.c.id == store_id)
                    .limit(1)
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        # 읽기 경로는 저장된 값을 그대로 보존한다(strict write / lenient read).
        # control_policies엔 16~30 CHECK가 없어 범위 밖 legacy 값이 있을 수 있고,
        # TemperatureRange() 검증으로 감싸면 조회가 500난다. 헬퍼가 finite 값은
        # model_construct로 validator를 우회해 보존하고, 비유한(NaN/inf) 쓰레기만
        # None으로 차단한다. 입력 검증은 write 경로가 계속 강제한다.
        temperature_range = self._mobile_temperature_range_or_none(
            row["min_target_temp"],
            row["max_target_temp"],
            context="get_store_settings",
        )

        # StoreSettingsView()는 중첩된 temperature_range를 재검증하므로(model_construct로 만든
        # 인스턴스도 부모 생성 시 다시 validator를 탄다) 부모도 model_construct로 조립해
        # 저장값을 보존한다.
        return StoreSettingsView.model_construct(
            temperature_range=temperature_range,
            business_hours=row["business_hours"],
        )

    def update_store_temperature_range(
        self,
        store_id: str,
        min_c: float,
        max_c: float,
    ) -> Optional[TemperatureRange]:
        """매장 대표 제어정책의 목표 온도범위를 갱신하고 반영된 값을 반환한다(대상 없으면 None)."""
        # 분류(M-2, 판단 갈림): control_policies UPDATE다. TemperatureRange 값객체 자체는
        # app/core/domain/models/control/values/temperature_range.py에 "control 도메인"
        # 값객체로 선언돼 있어 표면만 보면 (가) 남의 몫으로 보인다. 그런데 여기서 갱신하는
        # 행은 store_id·aircon_id IS NULL인 "매장 대표 정책" 하나뿐이고(제약
        # uq_control_policies_active_store_default), 그 행의 생성(create_store)·조회
        # (get_store_settings)를 이미 이 파일이 쥐고 있다 — 쓰기만 떼어 새 저장소로
        # 옮기면 같은 한 행의 CRUD가 두 저장소로 갈린다. 받을 저장소도 없다(자동제어
        # 관련 control 저장소는 작업 R·L에서 대부분 철거돼, 프로덕션에서 이 슬라이스를
        # 읽고 쓰는 것이 store뿐이다 — dev_seed.py 의 upsert 는 dev 전용이라 뺀다).
        # 그래서 옮기지 않았다.
        #
        # 잔류(원자성, D-store): default_target_temp의 greatest(min, least(default, max))
        # 클램프는 업무 규칙("목표 온도는 항상 새 범위 안에 있어야 한다")이지만 SQL 밖으로
        # 빼지 않는다 — 클램프가 현재 저장된 default_target_temp를 입력으로 쓰는데, 그
        # 값을 먼저 SELECT한 뒤 Python에서 계산해 다시 UPDATE하면 두 스텝 사이에 동시
        # 갱신이 끼어들 수 있다(행 잠금 없이 read-then-write). 한 UPDATE 문 안에서
        # DB가 현재 값을 읽고 계산하고 쓰는 걸 한 번에 하면 그 경쟁이 없다.
        control_policies = ControlPolicyRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    update(control_policies)
                    .where(
                        control_policies.c.store_id == store_id,
                        control_policies.c.aircon_id.is_(None),
                        control_policies.c.status == "ACTIVE",
                    )
                    .values(
                        min_target_temp=min_c,
                        max_target_temp=max_c,
                        default_target_temp=func.greatest(
                            min_c, func.least(control_policies.c.default_target_temp, max_c)
                        ),
                        updated_at=func.now(),
                    )
                    .returning(control_policies.c.min_target_temp, control_policies.c.max_target_temp)
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        # RETURNING으로 되읽은 DB 값 반환도 읽기 경로다. 입력값은 usecase(:19)에서
        # 이미 TemperatureRange()로 검증됐으므로 여기선 저장값을 validator로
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
        stores = StoreRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    update(stores)
                    .where(stores.c.id == store_id)
                    .values(business_hours=business_hours, updated_at=func.now())
                    .returning(stores.c.business_hours)
                )
                .mappings()
                .first()
            )

        if row is None:
            return None
        return row["business_hours"] or self._empty_business_hours()

    def get_store_status_snapshot(self, store_id: str) -> Optional[StoreStatusSnapshotView]:
        """모바일 홈용 매장 현황 스냅샷(정책·센서·제어 상태 집계)을 반환한다(없으면 None)."""
        # 분류(M-2): 아래 LATERAL 5개(latest_sensor·latest_pause·latest_command·ac_stats·
        # savings)는 전부 읽기 전용 — 모바일 홈 "매장 현황" 한 화면을 조립하는 집계다.
        # comfort_feedback(latest_pause)·device_commands(latest_command)·control_decisions
        # (savings)를 store 저장소가 직접 읽지만, 업무 판정(피드백 처리·명령 발행·제어
        # 판단)은 하지 않고 이미 쌓인 값을 그대로 읽어 보여줄 뿐이다. LATERAL은 작업 C-1이
        # 여기서 SQLAlchemy `.lateral()`로 재작성했다(아래 각 서브쿼리 주석 참조).
        stores = StoreRow.__table__
        control_policies = ControlPolicyRow.__table__
        sensor_readings = SensorReadingRow.__table__
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        comfort_feedback = ComfortFeedbackRow.__table__
        device_commands = DeviceCommandRow.__table__
        aircons = AirconRow.__table__
        control_decisions = ControlDecisionRow.__table__

        # B-a: 매장 귀속은 허브 소속 기준 (언페어 노드 리딩 유지)
        latest_sensor = (
            select(sensor_readings.c.temperature, sensor_readings.c.humidity, sensor_readings.c.measured_at)
            .select_from(
                sensor_readings.join(nodes, nodes.c.id == sensor_readings.c.node_id).join(
                    hubs, and_(hubs.c.id == nodes.c.hub_id, hubs.c.store_id == stores.c.id)
                )
            )
            .where(nodes.c.node_type == "SENSOR_NODE")
            .order_by(sensor_readings.c.measured_at.desc(), sensor_readings.c.id.desc())
            .limit(1)
            .lateral("latest_sensor")
        )

        # FIXME(store 규칙 회수, 부분 처리): "자동제어 중지 요청이 N분간 유효하다"는
        #   도메인 규칙이 SQL 문자열 안에 있(었)다. 이 값을 설명하는 문장이 코드·docs·spec
        #   어디에도 없어(전체 grep 0건) "30분"이라는 숫자 자체의 타당성은 여전히 미해결
        #   이다 — 리팩터가 임의로 정할 수 없다. 결정된 것은 "환경변수로 뺀다"는 조치뿐
        #   이라(TEMPIO_STORE_PAUSE_AUTOMATION_WINDOW_MINUTES) 하드코딩 30을
        #   self.pause_automation_window_minutes(생성자 주입, 기본값 30 유지)로 바꿨다.
        #   지금 안 터지는 건 제어가 기동하지 않아(main.py:76) 중지 요청의
        #   만료가 실제 냉방 동작으로 이어지지 않기 때문이다 — 제어를 켜는 순간
        #   "사장님이 누른 중지가 언제 풀리는가"가 곧바로 체감된다.
        #   ⚠️ 착수 전 제품 확인 필요(왜 N분인가) — 미해결로 남긴다.
        latest_pause = (
            select(comfort_feedback.c.created_at)
            .where(
                comfort_feedback.c.store_id == stores.c.id,
                comfort_feedback.c.feedback_type == "PAUSE_AUTOMATION",
                comfort_feedback.c.created_at
                >= func.now() - func.make_interval(0, 0, 0, 0, 0, self.pause_automation_window_minutes),
            )
            .order_by(comfort_feedback.c.created_at.desc(), comfort_feedback.c.id.desc())
            .limit(1)
            .lateral("latest_pause")
        )

        direct_aircon = aircons.alias("direct_aircon")
        target_node = nodes.alias("target_node")
        node_aircon = aircons.alias("node_aircon")
        decision = control_decisions.alias("decision")
        lc_dc = device_commands.alias("dc")
        last_applied_at_expr = func.coalesce(lc_dc.c.acked_at, lc_dc.c.created_at)
        latest_command = (
            select(last_applied_at_expr.label("last_applied_at"))
            .select_from(
                lc_dc.outerjoin(direct_aircon, direct_aircon.c.id == lc_dc.c.aircon_id)
                .outerjoin(target_node, target_node.c.id == lc_dc.c.node_id)
                .outerjoin(node_aircon, node_aircon.c.id == target_node.c.aircon_id)
                .outerjoin(decision, decision.c.id == lc_dc.c.decision_id)
            )
            .where(
                lc_dc.c.status == "ACKED",
                or_(
                    direct_aircon.c.store_id == stores.c.id,
                    node_aircon.c.store_id == stores.c.id,
                    decision.c.store_id == stores.c.id,
                ),
            )
            .order_by(last_applied_at_expr.desc(), lc_dc.c.id.desc())
            .limit(1)
            .lateral("latest_command")
        )

        ac_stats_aircons = aircons.alias("a")
        ac_stats = (
            select(func.count().cast(Integer).label("ac_count"))
            .select_from(ac_stats_aircons)
            .where(ac_stats_aircons.c.store_id == stores.c.id, ac_stats_aircons.c.status == "ACTIVE")
            .lateral("ac_stats")
        )

        # 보고(D-store ③, 병합 보류): 이 SUM은 postgres_insights_repository.py의
        # get_dashboard_savings_estimate_inputs + SavingsEstimateService(정본, SAVING_ACTIONS
        # = {"COOL_OFF","FAN_ONLY"})와 절감 산정 규칙이 갈라져 있다 — 여기만
        # rated_kw IS NOT NULL 을 SQL에서 걸러 부분합을 내는데, SavingsEstimateService는
        # 후보 중 하나라도 avoided_runtime_min·rated_kw가 없으면 전체를
        # confidence="insufficient_data"(수치 전부 None)로 반환한다(all-or-nothing).
        # rated_kw는 nullable이라(orm/device.py) 두 경로가 실제로 다른 숫자를 낼 수 있다.
        # 다만 아래 SELECT가 채우는 StoreStatusSnapshotView.rated_power_kw·
        # avoided_runtime_min은 현재 어떤 usecase/router도 읽지 않는다(실측: get_store_
        # status_snapshot_usecase.py의 savings_estimate 응답 조각은 insights_repository +
        # SavingsEstimateService 경로만 쓴다) — 죽은 계산이라 사용자에게 보이는 숫자가
        # 갈리는 중은 아니다. 그래도 "어느 쪽이 정답이냐"는 제품 판단이 필요해 합치지
        # 않고 보고만 한다(그르게 합치면 dead였던 값이 조용히 살아날 수 있다).
        savings_aircons = aircons.alias("a")
        savings_cd = control_decisions.alias("cd")
        savings_dc = device_commands.alias("dc")
        savings = (
            select(
                func.sum(savings_aircons.c.rated_kw).cast(Numeric).label("rated_power_kw"),
                func.sum(savings_cd.c.reasoning["avoided_runtime_min"].astext.cast(Integer))
                .cast(Integer)
                .label("avoided_runtime_min"),
            )
            .select_from(savings_cd.join(savings_aircons, savings_aircons.c.id == savings_cd.c.aircon_id))
            .where(
                savings_cd.c.store_id == stores.c.id,
                savings_cd.c.command_issued.is_(True),
                savings_cd.c.decided_action.in_(["COOL_OFF", "FAN_ONLY"]),
                savings_cd.c.reasoning["avoided_runtime_min"].astext.op("~")("^[0-9]+$"),
                savings_aircons.c.rated_kw.is_not(None),
                exists(
                    select(literal(1))
                    .select_from(savings_dc)
                    .where(savings_dc.c.decision_id == savings_cd.c.id, savings_dc.c.status == "ACKED")
                ),
                savings_cd.c.cycle_at >= func.date_trunc("day", func.now()),
                savings_cd.c.cycle_at < func.date_trunc("day", func.now()) + func.make_interval(0, 0, 0, 1),
            )
            .lateral("savings")
        )

        stmt = (
            select(
                stores.c.id.cast(Text).label("store_id"),
                stores.c.name.label("store_name"),
                stores.c.status.label("store_status"),
                control_policies.c.id.is_not(None).label("active_policy_exists"),
                control_policies.c.min_target_temp,
                control_policies.c.max_target_temp,
                latest_sensor.c.temperature.label("latest_temperature_c"),
                latest_sensor.c.humidity.label("latest_humidity_percent"),
                latest_sensor.c.measured_at.label("latest_sensor_seen_at"),
                latest_pause.c.created_at.label("pause_reflected_at"),
                latest_command.c.last_applied_at,
                func.coalesce(ac_stats.c.ac_count, stores.c.aircon_count, 0).label("ac_count"),
                savings.c.rated_power_kw,
                savings.c.avoided_runtime_min,
            )
            .select_from(
                stores.outerjoin(
                    control_policies,
                    and_(
                        control_policies.c.store_id == stores.c.id,
                        control_policies.c.aircon_id.is_(None),
                        control_policies.c.status == "ACTIVE",
                    ),
                )
                .outerjoin(latest_sensor, true())
                .outerjoin(latest_pause, true())
                .outerjoin(latest_command, true())
                .outerjoin(ac_stats, true())
                .outerjoin(savings, true())
            )
            .where(stores.c.id == store_id)
            .limit(1)
        )

        with self.session_factory() as session:
            row = session.execute(stmt).mappings().first()

        if row is None:
            return None

        return StoreStatusSnapshotView(
            store_id=row["store_id"],
            store_name=row["store_name"],
            store_status=row["store_status"],
            active_policy_exists=bool(row["active_policy_exists"]),
            policy_min_c=_float_or_none(row["min_target_temp"]),
            policy_max_c=_float_or_none(row["max_target_temp"]),
            latest_temperature_c=_float_or_none(row["latest_temperature_c"]),
            latest_humidity_percent=_float_or_none(row["latest_humidity_percent"]),
            latest_sensor_seen_at=row["latest_sensor_seen_at"],
            pause_reflected_at=row["pause_reflected_at"],
            last_applied_at=row["last_applied_at"],
            ac_count=int(row["ac_count"] or 0),
            rated_power_kw=_float_or_none(row["rated_power_kw"]),
            avoided_runtime_min=row["avoided_runtime_min"],
        )

    def list_store_zone_snapshots(self, store_id: str) -> list[StoreZoneSnapshotView]:
        """TG-193: 매장 ACTIVE 에어컨별(zone) 최신 센서 스냅샷.

        zone 귀속은 nodes.aircon_id 페어링 기준(SENSOR_NODE) — 언페어 노드(aircon_id null)의
        리딩은 제외된다(매장 대표 sensor_status의 허브 귀속(B-a)과 의도된 차이).
        중복 SENSOR_NODE(OFFLINE 교체 등)가 있어도 LATERAL limit 1로 최신 리딩 1개만 잡는다.
        리딩 없는 에어컨도 포함(latest_* None). 정렬은 이름 → 생성순으로 일관되게.
        """
        # 분류(M-2): aircons·sensor_readings·nodes 조회 — zone(에어컨)별 최신 센서
        # 스냅샷을 만드는 읽기 투영이다(쓰기 0). LATERAL은 작업 C-1이 `.lateral()`로
        # 재작성했다(아래 latest 서브쿼리).
        aircons = AirconRow.__table__
        sensor_readings = SensorReadingRow.__table__
        nodes = NodeRow.__table__

        latest = (
            select(sensor_readings.c.temperature, sensor_readings.c.humidity, sensor_readings.c.measured_at)
            .select_from(sensor_readings.join(nodes, nodes.c.id == sensor_readings.c.node_id))
            .where(nodes.c.aircon_id == aircons.c.id, nodes.c.node_type == "SENSOR_NODE")
            .order_by(sensor_readings.c.measured_at.desc(), sensor_readings.c.id.desc())
            .limit(1)
            .lateral("latest")
        )

        stmt = (
            select(
                aircons.c.id.cast(Text).label("aircon_id"),
                aircons.c.name.label("aircon_name"),
                latest.c.temperature.label("latest_temperature_c"),
                latest.c.humidity.label("latest_humidity_percent"),
                latest.c.measured_at.label("latest_sensor_seen_at"),
            )
            .select_from(aircons.outerjoin(latest, true()))
            .where(aircons.c.store_id == store_id, aircons.c.status == "ACTIVE")
            .order_by(aircons.c.name.asc(), aircons.c.created_at.asc(), aircons.c.id.asc())
        )

        with self.session_factory() as session:
            rows = session.execute(stmt).mappings().all()

        return [
            StoreZoneSnapshotView(
                aircon_id=row["aircon_id"],
                aircon_name=row["aircon_name"],
                latest_temperature_c=_float_or_none(row["latest_temperature_c"]),
                latest_humidity_percent=_float_or_none(row["latest_humidity_percent"]),
                latest_sensor_seen_at=row["latest_sensor_seen_at"],
            )
            for row in rows
        ]

    def get_store_schedule(self, store_id: str) -> Optional[StoreSchedule]:
        """stores.schedule JSONB 조회 → StoreSchedule 반환.
        매장 없음 → None. 깨진 JSONB → ValidationError 잡아 StoreSchedule() 강하 + 에러 로그.
        """
        # 판정(D-store, 파싱 실패 삼킴): 의도된 관용(strict write / lenient read, 파일 내
        # get_store_settings·_mobile_temperature_range_or_none과 같은 원칙)이다 — 사고가
        # 아니다. 쓰기(save_store_schedule)는 이미 검증된 StoreSchedule 도메인 객체만
        # 받으므로 정상 경로에서 깨진 JSONB가 새로 생기지 않는다. null·비dict·검증 실패는
        # 전부 레거시/외부 변조 방어용이라, 조회를 500으로 죽이는 대신 에러 로그를 남기고
        # 빈 StoreSchedule()로 내려간다 — 그대로 두고 이유만 밝힌다.
        stores = StoreRow.__table__
        with self.session_factory() as session:
            row = session.execute(select(stores.c.schedule).where(stores.c.id == store_id)).mappings().first()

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
        #
        #   UPDATE(작업 R, 2026-07-27): 위 문단이 말하던 "남은 유일한 독자"도 없어졌다.
        #   ManageOverrideUsecase가 「사용처 0 경로 정리」로 철거되며 OVERRIDE_OUTSIDE_
        #   BUSINESS_HOURS 에러코드도 raiser 0건이라 함께 삭제했다(dashboard_error_code.py).
        #   실측: resolve_schedule_state·compute_setpoint_until의 프로덕션 호출자는 이제
        #   0건 — 호출하는 코드가 남은 곳은 domain/services/__init__.py의 re-export와
        #   tests/unit/test_store_schedule.py다(그 밖엔 store/values/schedule.py의
        #   소비처 주석이 이름만 언급한다). 즉 이 컬럼은 지금 어떤 프로덕션 경로도
        #   읽지 않는다. 원문은 삭제 당시의 판단 근거로 남겨둔다(지우지 않는다).
        schedule_dict = json.loads(schedule.model_dump_json())
        stores = StoreRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    update(stores)
                    .where(stores.c.id == store_id)
                    .values(schedule=schedule_dict, updated_at=func.now())
                    .returning(stores.c.schedule)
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
            # 판정(D-store, 파싱 실패 삼킴): 쓰기 자체는 이미 성공했다(위 UPDATE·commit).
            # 이 실패는 "RETURNING으로 되읽은 값을 재검증"하는 방어적 이중 확인 단계일
            # 뿐이라, 실패해도 쓰기를 롤백하거나 예외를 전파하지 않는다 — 이미 검증을
            # 통과해 들어온 입력 schedule(파라미터) 객체를 그대로 돌려주는 게 안전하고
            # 정확하다(그 값이 곧 방금 직렬화해 저장한 값이다). get_store_schedule과 같은
            # strict write / lenient read 원칙의 쓰기측 대응 — 사고가 아니라 의도다.
            _logger.error(
                "save_store_schedule: post-write validate failed for store %s: %s",
                store_id,
                exc,
            )
            return schedule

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
    def _mobile_temperature_range_or_none(
        min_raw: object,
        max_raw: object,
        *,
        context: str,
    ) -> Optional[TemperatureRange]:
        """DB 저장 온도값을 읽기 경로용 TemperatureRange로 변환.

        strict write / lenient read 원칙: finite 값은 범위 밖(legacy 10·40 등)이라도
        model_construct로 validator를 우회해 저장값을 왜곡 없이 그대로 보존한다.

        단, 비유한(NaN·inf·-inf) 값은 DB CHECK(min ≤ default ≤ max 순서만 검사)를
        통과해 저장될 수 있는데, 보존해봤자 JSONResponse 직렬화에서
        `Out of range float values are not JSON compliant`로 500을 유발하는 쓰레기다.
        보존 의미가 없으므로 repo 경계에서 정책 없음(None)으로 차단하고 에러 로그를 남긴다.
        """
        min_c = _float_or_none(min_raw)
        max_c = _float_or_none(max_raw)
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
        return TemperatureRange.model_construct(min_c=min_c, max_c=max_c)
