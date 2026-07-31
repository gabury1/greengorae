"""StoreQueries 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlalchemy import (
    Integer,
    Text,
    and_,
    func,
    or_,
    select,
    true,
)
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.control import (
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
    StoreStatusSnapshotView,
    StoreZoneSnapshotView,
)
from app.core.ports.queries.store_queries import StoreQueries


class PostgresStoreQueries(StoreQueries):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(정본 store 저장소와 동형).

    메서드 하나 = `Session` 하나. 조회 전용이라 쓰기 트랜잭션(`write_tx()`)이 없다 —
    `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시 Session.close()의
    암묵적 rollback으로 닫힌다.

    정본(postgres_store_repository.py)과는 **파일 단위로 남남**이다 — import-linter
    독립성 계약이 파일 단위라 서로 import 하지 않는다. 두 쪽이 함께 쓰는 헬퍼는
    접두사 없는 공유 모듈에 있다(row_converters.py · member_clauses.py).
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
            # postgres_hub_repository.py의 _hub, postgres_node_repository.py의 _node)로
            # 판정한다. DB status는 여전히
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

    def get_store_status_snapshot(self, store_id: str) -> Optional[StoreStatusSnapshotView]:
        """모바일 홈용 매장 현황 스냅샷(정책·센서·제어 상태 집계)을 반환한다(없으면 None)."""
        # 분류(M-2): 아래 LATERAL 4개(latest_sensor·latest_pause·latest_command·ac_stats)는
        # 전부 읽기 전용 — 모바일 홈 "매장 현황" 한 화면을 조립하는 집계다.
        # comfort_feedback(latest_pause)·device_commands(latest_command)를 store 저장소가
        # 직접 읽지만, 업무 판정(피드백 처리·명령 발행)은 하지 않고 이미 쌓인 값을 그대로
        # 읽어 보여줄 뿐이다. LATERAL은 작업 C-1이 여기서 SQLAlchemy `.lateral()`로
        # 재작성했다(아래 각 서브쿼리 주석 참조).
        #
        # 절감 LATERAL 은 걷었다 — 근거였던 자동제어 판단 이력이 사라져 항상 빈 합계였고,
        # 채우던 필드(rated_power_kw·avoided_runtime_min)를 읽는 곳도 0건이었다.
        # 모바일 홈의 절감 조각은 insights_repository + SavingsEstimateService 경로가 낸다.
        stores = StoreRow.__table__
        control_policies = ControlPolicyRow.__table__
        sensor_readings = SensorReadingRow.__table__
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        comfort_feedback = ComfortFeedbackRow.__table__
        device_commands = DeviceCommandRow.__table__
        aircons = AirconRow.__table__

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
        #   착수 전 제품 확인 필요(왜 N분인가) — 미해결로 남긴다.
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
        lc_dc = device_commands.alias("dc")
        last_applied_at_expr = func.coalesce(lc_dc.c.acked_at, lc_dc.c.created_at)
        latest_command = (
            select(last_applied_at_expr.label("last_applied_at"))
            .select_from(
                lc_dc.outerjoin(direct_aircon, direct_aircon.c.id == lc_dc.c.aircon_id)
                .outerjoin(target_node, target_node.c.id == lc_dc.c.node_id)
                .outerjoin(node_aircon, node_aircon.c.id == target_node.c.aircon_id)
            )
            .where(
                lc_dc.c.status == "ACKED",
                or_(
                    direct_aircon.c.store_id == stores.c.id,
                    node_aircon.c.store_id == stores.c.id,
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
