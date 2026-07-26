"""StoreRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

import json
import logging
import math
from typing import Optional
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import bindparam, literal, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.row_converters import (
    _float_or_none,
    _iso_or_none,
)
from app.core.domain.models import TemperatureRange
from app.core.domain.models.store.values.schedule import StoreSchedule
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
    `session.commit()`으로 명시 커밋하고, 읽기 메서드는 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        device_offline_threshold_seconds: int = 90,
        hub_offline_threshold_seconds: int = 900,
    ):
        self.session_factory = session_factory
        # 노드 오프라인 판정 임계 — 센서 리포트 주기 기준, 조회 시 표시만 (DB status 불변)
        self.device_offline_threshold_seconds = device_offline_threshold_seconds
        # 허브 오프라인 판정 임계 — heartbeat(hub_status) 주기 5분×3 기준
        self.hub_offline_threshold_seconds = hub_offline_threshold_seconds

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
        with self.session_factory() as session:
            session.execute(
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
            # 분류(M-2, store 저장소 잔여 정리): 아래는 control_policies write지만 이관하지
            # 않는다 — 매장 행과 기본 정책 행을 단일 트랜잭션으로 함께 써야 한다는 게 위
            # docstring의 계약이다. 별도 저장소로 쪼개면 두 커밋이 갈려 원자성이 깨진다.
            # M-3(delete_aircon의 control_policies FK 정리, git 4cf8284)과 같은 판단 기준 —
            # 받을 저장소가 있어도 트랜잭션 경계가 우선한다.
            session.execute(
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
            session.commit()
        return store_id

    def list_store_summaries(self) -> list[StoreSummaryView]:
        """대시보드 매장 목록용 요약(상태·온라인 집계 포함) 리스트를 반환한다."""
        # 분류(M-2): 아래 hubs·aircons·nodes·sensor_readings 조회는 남의 테이블이지만
        # 쓰기는 0 — 매장 목록의 온라인 집계·최신 리딩을 계산하기 위한 읽기 투영이다.
        with self.session_factory() as session:
            rows = (
                session.execute(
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
        with self.session_factory() as session:
            store = (
                session.execute(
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
                session.execute(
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
                session.execute(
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
                session.execute(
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
                session.execute(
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
                session.execute(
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
                session.execute(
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
            StoreOwnerView(
                member_id=owner["member_id"],
                name=owner["name"],
                email=owner["email"],
                phone=owner["phone"],
            )
            for owner in owner_rows
        ]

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
                    status=row["status"],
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
                    status=row["status"],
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
        with self.session_factory() as session:
            row = (
                session.execute(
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
        with self.session_factory() as session:
            row = (
                session.execute(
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
            session.commit()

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
        with self.session_factory() as session:
            row = (
                session.execute(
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
            session.commit()

        if row is None:
            return None
        return row["business_hours"] or self._empty_business_hours()

    def get_store_status_snapshot(self, store_id: str) -> Optional[StoreStatusSnapshotView]:
        """모바일 홈용 매장 현황 스냅샷(정책·센서·제어 상태 집계)을 반환한다(없으면 None)."""
        # 분류(M-2): 아래 LATERAL 4개(latest_sensor·latest_pause·latest_command·savings)와
        # ac_stats는 전부 읽기 전용 — 모바일 홈 "매장 현황" 한 화면을 조립하는 집계다.
        # comfort_feedback(latest_pause)·device_commands(latest_command)·control_decisions
        # (savings)를 store 저장소가 직접 읽지만, 업무 판정(피드백 처리·명령 발행·제어
        # 판단)은 하지 않고 이미 쌓인 값을 그대로 읽어 보여줄 뿐이다. LATERAL 자체는
        # 건드리지 않는다(재작성은 작업 C-1 소관).
        with self.session_factory() as session:
            row = (
                session.execute(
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
                        -- FIXME(store 규칙 회수): "자동제어 중지 요청이 30분간 유효하다"는 도메인
                        --   규칙이 SQL 문자열 안에 있다. 이 값을 설명하는 문장이 코드·docs·spec
                        --   어디에도 없어(전체 grep 0건) 리팩터가 임의로 정할 수 없다.
                        --   지금 안 터지는 건 제어가 기동하지 않아(main.py:76) 중지 요청의
                        --   만료가 실제 냉방 동작으로 이어지지 않기 때문이다 — 제어를 켜는 순간
                        --   "사장님이 누른 중지가 언제 풀리는가"가 곧바로 체감된다.
                        --   ⚠️ 착수 전 제품 확인 필요(왜 30분인가).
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
        # 스냅샷을 만드는 읽기 투영이다(쓰기 0). LATERAL은 건드리지 않는다(C-1 소관).
        with self.session_factory() as session:
            rows = (
                session.execute(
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
        with self.session_factory() as session:
            row = (
                session.execute(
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
        with self.session_factory() as session:
            row = (
                session.execute(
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
            session.commit()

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
