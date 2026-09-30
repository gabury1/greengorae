"""dashboard_router 52개 엔드포인트의 wire 스냅샷.

이 라우터는 응답을 만드는 **경로가 두 가지로 갈려 있다**:

1) `return SuccessResponse(data=...)` — pydantic 모델을 돌려주므로 FastAPI가
   `response_model`로 검증·직렬화한다. 필드 순서는 response DTO 선언 순서.
2) `return success(...)` — JSONResponse를 직접 돌려주므로 `response_model`이
   선언돼 있어도 건너뛴다. 필드 순서는 유스케이스가 준 도메인 모델/dict의 순서.

같은 라우터 안에서 두 경로가 섞여 있어 봉투 모양·키 순서·null 처리가 엔드포인트마다
다를 수 있다. 그 차이를 눈으로 확인 가능하게 박제하는 것이 이 파일의 목적이다.
"""

from __future__ import annotations

from datetime import date, time
from decimal import Decimal
from uuid import UUID

from app.core.application.store.store.list_stores_usecase import (
    StoreListResult,
    StoreSummaryResult,
)
from app.core.domain.models.device.device_command import DeviceCommand
from app.core.domain.models.device.enums.command_source import CommandSource
from app.core.domain.models.device.enums.command_status import CommandStatus
from app.core.domain.models.device.enums.command_type import CommandType

from app.common.dependencies import (
    get_aircon_detail_usecase,
    get_archive_dashboard_membership_usecase,
    get_cancel_work_order_usecase,
    get_complete_work_order_usecase,
    get_create_aircon_usecase,
    get_create_dashboard_membership_usecase,
    get_create_store_invitation_usecase,
    get_create_store_usecase,
    get_create_work_order_usecase,
    get_dashboard_commands_logs_usecase,
    get_dashboard_list_stores_usecase,
    get_manual_control_usecase,
    get_dashboard_sensor_reading_logs_usecase,
    get_dashboard_store_detail_usecase,
    get_dashboard_user_usecase,
    get_delete_aircon_usecase,
    get_get_control_status_usecase,
    get_get_store_schedule_usecase,
    get_hub_detail_usecase,
    get_list_aircons_with_nodes_usecase,
    get_list_dashboard_memberships_usecase,
    get_list_dashboard_members_usecase,
    get_list_devices_usecase,
    get_list_hubs_usecase,
    get_list_unassigned_nodes_usecase,
    get_list_unassigned_hubs_usecase,
    get_list_work_orders_usecase,
    get_pair_nodes_with_aircon_usecase,
    get_delete_device_usecase,
    get_register_device_usecase,
    get_restore_device_usecase,
    get_retire_device_usecase,
    get_update_device_usecase,
    get_assign_hub_usecase,
    get_place_node_on_hub_usecase,
    get_unplace_node_from_hub_usecase,
    get_sync_hub_whitelist_usecase,
    get_get_hub_whitelist_usecase,
    get_assign_aircon_to_zone_usecase,
    get_create_zone_usecase,
    get_delete_zone_usecase,
    get_detach_aircon_from_zone_usecase,
    get_list_zones_usecase,
    get_revoke_store_invitation_usecase,
    get_save_store_schedule_usecase,
    get_save_zone_schedule_usecase,
    get_suspend_dashboard_member_usecase,
    get_transfer_store_owner_usecase,
    get_unpair_node_from_aircon_usecase,
    get_unassign_hub_usecase,
    get_update_aircon_usecase,
    get_update_dashboard_membership_usecase,
    get_update_dashboard_member_usecase,
    get_update_zone_usecase,
    get_work_order_detail_usecase,
    get_zone_detail_usecase,
    get_list_zone_schedule_changes_usecase,
    get_zone_schedule_usecase,
)
from app.common.error import AppException, DeviceErrorCode, StoreErrorCode, ZoneErrorCode
from app.core.application.control.get_control_status_usecase import ControlStatusResult
from app.core.application.insights.list_zone_schedule_changes_usecase import (
    ZoneScheduleChangeResult,
    ZoneScheduleChangesPageResult,
)
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.application.membership.create_store_invitation_usecase import StoreInvitationIssuedResult
from app.core.application.membership.revoke_store_invitation_usecase import StoreInvitationRevokedResult
from app.core.application.control.manual_control_usecase import ManualControlResult
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.store.values.schedule import (
    OperatingHourGroup,
    OperatingSchedule,
    PeakPeriod,
    SpecialDay,
    StoreSchedule,
    TemperatureSchedule,
)
from app.core.ports.contracts.composite import AirconWithNodesView, HubWithNodesView
from app.core.application.device.device.list_devices_usecase import DeviceListResult
from app.core.application.device.device.update_device_usecase import DeviceUpdatedResult
from app.core.domain.models.device.values.hub_whitelist_publication import HubWhitelistPublication
from app.core.application.device.node.place_node_on_hub_usecase import PlaceNodeOnHubResult
from app.core.application.device.node.unplace_node_from_hub_usecase import UnplaceNodeFromHubResult
from app.core.application.device.hub.sync_hub_whitelist_usecase import SyncHubWhitelistResult
from app.core.application.device.hub.get_hub_whitelist_usecase import (
    GetHubWhitelistResult,
    HubWhitelistDesired,
)
from app.core.application.device.result.node_detail_result import NodeDetailResult
from app.core.application.device.result.command_log_result import CommandLogResult, CommandLogsPageResult
from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.application.device.result.device_result import DeviceResult
from app.core.application.device.result.sensor_reading_log_result import (
    SensorReadingLogResult,
    SensorReadingLogsPageResult,
)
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
from app.core.ports.contracts.telemetry import SensorReadingLogView
from app.core.ports.contracts.work_order import (
    WorkOrderDetailView,
    WorkOrderDeviceView,
    WorkOrderSummaryView,
)
from app.core.application.ops.result.work_order_close_result import WorkOrderCloseResult
from app.core.application.ops.result.work_order_detail_result import WorkOrderDetailResult
from app.core.application.ops.list_work_orders_usecase import WorkOrderSummaryResult
from app.core.application.membership.transfer_store_owner_usecase import OwnerTransferResult
from app.core.application.member.result.member_detail_result import MemberDetailResult
from app.core.application.member.list_members_usecase import MemberListResult
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.application.store.store.create_store_usecase import (
    OwnerInvitationResult,
    StoreCreatedResult,
)
from app.core.application.zone.zone.list_zones_usecase import (
    ZoneListItemResult,
    ZoneListResult,
    ZoneModeBadgeResult,
)
from app.core.application.zone.result.zone_detail_result import ZoneDetailResult, ZoneResult
from app.core.application.zone.result.zone_schedule_result import (
    ZoneScheduleEntryResult,
    ZoneScheduleResult,
)
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.rule_action import RuleAction
from app.core.domain.models.zone.enums.rule_comparison import RuleComparison
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.values.rule import RuleCondition, ZoneScheduleRule
from app.core.domain.models.zone.zone import Zone

from tests.wire.conftest import (
    AIRCON_ID,
    AIRCON_UUID,
    DT,
    DT2,
    DT_ISO,
    HUB_ID,
    HUB_UUID,
    IR_NODE_ID,
    IR_NODE_UUID,
    MEMBER_ID,
    MEMBER_UUID,
    MEMBERSHIP_ID,
    MEMBERSHIP_UUID,
    OLD_HUB_UUID,
    SENSOR_NODE_ID,
    SENSOR_NODE_UUID,
    STORE_ID,
    STORE_UUID,
    WORK_ORDER_ID,
    WORK_ORDER_UUID,
    ZONE_ID,
    ZONE_UUID,
    assert_wire,
    astub,
    stub,
)

BASE = "/api/v1/dashboard"

# ---------------------------------------------------------------------------
# 공통 fixture 데이터 (전부 고정값 — 실행마다 같아야 스냅샷이 성립한다)
# ---------------------------------------------------------------------------

MEMBERSHIP = MembershipResult(
    id=MEMBERSHIP_UUID,
    member_id=MEMBER_UUID,
    store_id=STORE_UUID,
    store_name="본죽 안양성원점",
    store_status="ACTIVE",
    store_role="owner",
    status="active",
    created_at=DT,
    updated_at=DT2,
)

USER = MemberDetailResult(
    id=MEMBER_UUID,
    email="owner@example.com",
    name="홍길동",
    phone="010-1234-5678",
    oauth_provider="kakao",
    is_platform_admin=False,
    status="active",
    withdrawn_at=None,
    created_at=DT,
    updated_at=DT2,
    memberships=[MEMBERSHIP],
)

# 전환 스냅샷 전용 — 대장 줄이 **노드**여야 한다. 허브는 용도 전환 자체가 막혀 있어
# (`hubs`/`nodes` 는 테이블이 다르다) 그 종류로 전환 응답을 박제하면 실제로는 못 나오는
# 모양을 계약처럼 보이게 둔다.
NODE_DEVICE = Device(
    mac_address="AA:BB:CC:DD:EE:02",
    device_type=DeviceType.IR_NODE,
    serial_no=None,
    model="TEMPIO-N1",
    firmware_version=None,
    note=None,
    retired_at=None,
    created_at=DT,
    updated_at=DT2,
)

DEVICE = Device(
    mac_address="AA:BB:CC:DD:EE:01",
    device_type=DeviceType.HUB,
    serial_no=None,
    model="TEMPIO-H1",
    firmware_version=None,
    note="창고 3번 선반",
    retired_at=None,
    created_at=DT,
    updated_at=DT2,
)

AIRCON = Aircon(
    id=AIRCON_UUID,
    store_id=STORE_UUID,
    name="홀 에어컨",
    brand="WINIA",
    protocol="TCL112AC",
    model=None,
    rated_kw=Decimal("2.5"),
    install_location="1층 홀",
    status="ACTIVE",
    created_at=DT,
    updated_at=DT2,
)

HUB = Hub(
    id=HUB_UUID,
    store_id=STORE_UUID,
    name="데모 허브",
    mac_address="AA:BB:CC:DD:EE:01",
    firmware_version="1.0.0",
    ip_address="192.168.0.10",
    status="ONLINE",
    node_count=2,
    last_seen_at=DT,
    created_at=DT,
    updated_at=DT2,
)

SENSOR_NODE = Node(
    id=SENSOR_NODE_UUID,
    aircon_id=AIRCON_UUID,
    hub_id=HUB_UUID,
    name="홀 센서",
    mac_address="AA:BB:CC:DD:EE:11",
    node_type="SENSOR_NODE",
    firmware_version="1.0.0",
    install_location="1층 홀 벽면",
    install_note=None,
    setpoint_offset=0.0,
    status="ONLINE",
    last_seen_at=DT,
    created_at=DT,
    updated_at=DT2,
)

IR_NODE = Node(
    id=IR_NODE_UUID,
    aircon_id=AIRCON_UUID,
    hub_id=HUB_UUID,
    name="홀 IR",
    mac_address="AA:BB:CC:DD:EE:12",
    node_type="IR_NODE",
    firmware_version="1.0.0",
    install_location=None,
    install_note=None,
    setpoint_offset=0.0,
    status="ONLINE",
    last_seen_at=DT,
    created_at=DT,
    updated_at=DT2,
)

SCHEDULE = StoreSchedule(
    operating=OperatingSchedule(
        hours=[OperatingHourGroup(days=[1, 2, 3, 4, 5], open="09:00", close="22:00")],
        special_days=[SpecialDay(date="2026-07-15", kind="closed", label="정기휴무")],
        closed_on_holidays=True,
    ),
    temperature=TemperatureSchedule(
        default_c=24.0,
        peaks=[PeakPeriod(start="12:00", end="14:00", target_c=23.0)],
    ),
)

WORK_ORDER_DEVICE_UUID = UUID("019700aa-0000-7000-8000-000000000032")

WORK_ORDER_DETAIL = WorkOrderDetailView(
    id=WORK_ORDER_UUID,
    store_id=STORE_UUID,
    installer_name="김기사",
    installer_phone="010-0000-0000",
    scheduled_date=date(2026, 7, 10),
    status="SCHEDULED",
    note="1층 홀 설치",
    completed_at=None,
    canceled_at=None,
    created_at=DT,
    store_name="본죽 안양성원점",
    devices=[
        WorkOrderDeviceView(
            id=WORK_ORDER_DEVICE_UUID,
            hub_id=HUB_UUID,
            node_id=None,
            device_kind="HUB",
            mac_address="AA:BB:CC:DD:EE:01",
            name="데모 허브",
            node_type=None,
            device_status="ONLINE",
        )
    ],
)


# ---------------------------------------------------------------------------
# users / memberships (SuccessResponse 경로 — response_model이 실제로 돈다)
# ---------------------------------------------------------------------------


def test_wire_dashboard_list_users(wire_app, client):
    stub(wire_app, get_list_dashboard_members_usecase, MemberListResult(items=[USER], total=1))

    assert_wire("dashboard_list_users", client.get(f"{BASE}/users"))


def test_wire_dashboard_create_user_is_closed(wire_app, client):
    """회원 생성 창구는 닫혀 있다 — 어떤 본문이든 501 로 거절한다(2026-07-28).

    전에는 대시보드에서 201 을 쓰는 두 엔드포인트 중 하나였다. 서비스가 회원을 만들어주지
    않기로 하면서 라우트만 남기고 막았다 — 404 로 지우지 않은 것은 "경로가 틀렸나"가 아니라
    "아직 안 만들었다"로 읽히게 하기 위해서다.
    """
    response = client.post(
        f"{BASE}/users",
        json={"email": "owner@example.com", "name": "홍길동", "phone": "010-1234-5678"},
    )

    assert response.status_code == 501
    assert response.json()["code"] == "MEMBER_CREATE_NOT_IMPLEMENTED"


def test_wire_dashboard_get_user(wire_app, client):
    stub(wire_app, get_dashboard_user_usecase, USER)

    assert_wire("dashboard_get_user", client.get(f"{BASE}/users/{MEMBER_ID}"))


def test_wire_dashboard_update_user(wire_app, client):
    stub(wire_app, get_update_dashboard_member_usecase, USER)

    response = client.patch(f"{BASE}/users/{MEMBER_ID}", json={"name": "홍길동"})

    assert_wire("dashboard_update_user", response)


def test_wire_dashboard_suspend_user(wire_app, client):
    suspended = MemberDetailResult(
        id=USER.id,
        email=USER.email,
        name=USER.name,
        phone=USER.phone,
        oauth_provider=USER.oauth_provider,
        is_platform_admin=USER.is_platform_admin,
        status="suspended",
        withdrawn_at=DT2,
        created_at=USER.created_at,
        updated_at=DT2,
        memberships=USER.memberships,
    )
    stub(wire_app, get_suspend_dashboard_member_usecase, suspended)

    # 자기 자신 정지는 forbid_self_target 이 403 으로 막는다(인가 층). 여기서 보는 건
    # 정지 성공 응답의 형태라, 세션과 다른 회원을 대상으로 부른다.
    other_member_id = "019700aa-0000-7000-8000-0000000000ff"
    assert_wire("dashboard_suspend_user", client.delete(f"{BASE}/users/{other_member_id}"))


def test_wire_dashboard_list_memberships(wire_app, client):
    stub(wire_app, get_list_dashboard_memberships_usecase, [MEMBERSHIP])

    assert_wire("dashboard_list_memberships", client.get(f"{BASE}/users/{MEMBER_ID}/memberships"))


def test_wire_dashboard_create_membership(wire_app, client):
    stub(wire_app, get_create_dashboard_membership_usecase, MEMBERSHIP)

    response = client.post(
        f"{BASE}/users/{MEMBER_ID}/memberships",
        json={"store_id": STORE_ID, "store_role": "staff"},
    )

    assert_wire("dashboard_create_membership", response)


def test_wire_dashboard_update_membership(wire_app, client):
    stub(wire_app, get_update_dashboard_membership_usecase, MEMBERSHIP)

    response = client.patch(
        f"{BASE}/users/{MEMBER_ID}/memberships/{MEMBERSHIP_ID}",
        json={"store_role": "manager"},
    )

    assert_wire("dashboard_update_membership", response)


def test_wire_dashboard_archive_membership(wire_app, client):
    archived = MembershipResult(
        id=MEMBERSHIP.id,
        member_id=MEMBERSHIP.member_id,
        store_id=MEMBERSHIP.store_id,
        store_name=MEMBERSHIP.store_name,
        store_status=MEMBERSHIP.store_status,
        store_role=MEMBERSHIP.store_role,
        status="archived",
        created_at=MEMBERSHIP.created_at,
        updated_at=DT2,
    )
    stub(wire_app, get_archive_dashboard_membership_usecase, archived)

    response = client.delete(f"{BASE}/users/{MEMBER_ID}/memberships/{MEMBERSHIP_ID}")

    assert_wire("dashboard_archive_membership", response)


def test_wire_dashboard_transfer_store_owner(wire_app, client):
    stub(
        wire_app,
        get_transfer_store_owner_usecase,
        OwnerTransferResult(store_id=STORE_UUID, owner=MEMBERSHIP, previous_owner=None),
    )

    response = client.put(f"{BASE}/stores/{STORE_ID}/owner", json={"member_id": MEMBER_ID})

    # previous_owner는 현재 항상 None — null로 나가는지 키가 사라지는지가 관전 포인트.
    assert_wire("dashboard_transfer_store_owner", response)


# ---------------------------------------------------------------------------
# stores
# ---------------------------------------------------------------------------


def test_wire_dashboard_create_store_without_invitation(wire_app, client):
    stub(wire_app, get_create_store_usecase, StoreCreatedResult(id=STORE_ID, name="본죽 안양성원점"))
    stub(wire_app, get_create_store_invitation_usecase, None)

    response = client.post(
        f"{BASE}/stores",
        json={"name": "본죽 안양성원점", "store_type": "restaurant", "address": "경기도 안양시"},
    )

    # response_model_exclude_none=True — owner_invitation 키가 아예 빠지는지 확인.
    assert_wire("dashboard_create_store_without_invitation", response, status_code=201)


def test_wire_dashboard_create_store_with_invitation(wire_app, client):
    # 초대 발급이 매장 생성 유즈케이스 **안**으로 들어갔다(08 문서 7판) — 라우터는 더 이상
    # 초대 유즈케이스를 안 부르므로 대역도 이 Result 하나로 끝난다.
    stub(
        wire_app,
        get_create_store_usecase,
        StoreCreatedResult(
            id=STORE_ID,
            name="본죽 안양성원점",
            owner_invitation=OwnerInvitationResult(
                store_id=STORE_UUID,
                connection_key="ABCD1234",
                invite_role=StoreRole.OWNER,
                expires_at=DT2,
            ),
        ),
    )

    response = client.post(
        f"{BASE}/stores",
        json={
            "name": "본죽 안양성원점",
            "store_type": "restaurant",
            "address": "경기도 안양시",
            "issue_owner_invitation": True,
        },
    )

    assert_wire("dashboard_create_store_with_invitation", response, status_code=201)


def test_wire_dashboard_list_stores(wire_app, client):
    stub(
        wire_app,
        get_dashboard_list_stores_usecase,
        StoreListResult(
            items=[
                StoreSummaryResult.of(
                    StoreSummaryView(
                        id=STORE_ID,
                        name="본죽 안양성원점",
                        region="경기",
                        status="ACTIVE",
                        latest_metric=MetricView(
                            temperature_c=25.5, humidity_percent=48.0, measured_at=DT_ISO
                        ),
                        devices=DeviceSummaryView(
                            online_hub_count=1,
                            total_hub_count=1,
                            online_node_count=2,
                            total_node_count=2,
                        ),
                        today_command_count=3,
                        alert_count=0,
                    )
                )
            ]
        ),
    )

    assert_wire("dashboard_list_stores", client.get(f"{BASE}/stores"))


def test_wire_dashboard_list_stores_uuid_case_passthrough(wire_app, client):
    """id 필드가 `str` 타입이라 대문자 UUID가 정규화 없이 그대로 나가는지 박제.

    같은 개념(id)이라도 `UUID` 타입 필드(AirconResponse.id 등)는 소문자로 정규화되고
    `str` 타입 필드는 원문 보존이다. 리팩터가 이 비대칭을 건드리면 여기가 먼저 깨진다.
    """
    stub(
        wire_app,
        get_dashboard_list_stores_usecase,
        StoreListResult(
            items=[
                StoreSummaryResult.of(
                    StoreSummaryView(
                        id=STORE_ID.upper(),
                        name="본죽 안양성원점",
                        region="경기",
                        status="ACTIVE",
                        latest_metric=None,
                        devices=DeviceSummaryView(
                            online_hub_count=0,
                            total_hub_count=0,
                            online_node_count=0,
                            total_node_count=0,
                        ),
                        today_command_count=0,
                        alert_count=0,
                    )
                )
            ]
        ),
    )

    assert_wire("dashboard_list_stores_uuid_case", client.get(f"{BASE}/stores"))


def test_wire_dashboard_get_store_detail(wire_app, client):
    stub(
        wire_app,
        get_dashboard_store_detail_usecase,
        StoreDetailView(
            id=STORE_ID,
            name="본죽 안양성원점",
            address="경기도 안양시",
            region="경기",
            store_type="restaurant",
            status="ACTIVE",
            owner=StoreOwnerView(
                member_id=MEMBER_ID, name="홍길동", email="owner@example.com", phone="010-1234-5678"
            ),
            owners=[
                StoreOwnerView(
                    member_id=MEMBER_ID, name="홍길동", email="owner@example.com", phone="010-1234-5678"
                )
            ],
            latest_metric=MetricView(temperature_c=25.5, humidity_percent=48.0, measured_at=DT_ISO),
            aircons=[
                AirconView(
                    id=AIRCON_ID,
                    name="홀 에어컨",
                    brand="WINIA",
                    protocol="TCL112AC",
                    status="ACTIVE",
                    model=None,
                    install_location="1층 홀",
                )
            ],
            hubs=[
                HubView(
                    id=HUB_ID,
                    name="데모 허브",
                    status="ONLINE",
                    firmware_version="1.0.0",
                    last_seen_at=DT_ISO,
                )
            ],
            nodes=[
                NodeView(
                    id=SENSOR_NODE_ID,
                    aircon_id=AIRCON_ID,
                    hub_id=HUB_ID,
                    name="홀 센서",
                    node_type="SENSOR_NODE",
                    status="ONLINE",
                    firmware_version="1.0.0",
                    last_seen_at=DT_ISO,
                )
            ],
            control_policy=PolicySummaryView(
                id="019700aa-0000-7000-8000-000000000051",
                mode="AUTO",
                status="ACTIVE",
                min_target_temp=22.0,
                max_target_temp=26.0,
                default_target_temp=24.0,
            ),
        ),
    )

    assert_wire("dashboard_get_store_detail", client.get(f"{BASE}/stores/{STORE_ID}"))


def test_wire_dashboard_sensor_reading_logs(wire_app, client):
    stub(
        wire_app,
        get_dashboard_sensor_reading_logs_usecase,
        SensorReadingLogsPageResult(
            items=[
                SensorReadingLogResult.of(
                    SensorReadingLogView(
                        id="019700aa-0000-7000-8000-0000000000a1",
                        node_id=SENSOR_NODE_ID,
                        temperature_c=25.5,
                        humidity_percent=48.0,
                        measured_at=DT_ISO,
                        extra={"lux": 120.0},
                    )
                )
            ],
            next_cursor=None,
        ),
    )

    assert_wire("dashboard_sensor_reading_logs", client.get(f"{BASE}/stores/{STORE_ID}/readings"))


def test_wire_dashboard_commands_logs(wire_app, client):
    stub(
        wire_app,
        get_dashboard_commands_logs_usecase,
        # 유즈케이스가 **Result** 를 돌려준다 — 저장값을 읽어 만료를 판정하고 화면 모양으로
        # 옮기는 것이 그쪽 몫이라, 대역도 그 계약을 그대로 흉내 낸다.
        # NOTE 구 스텁은 `source="DASHBOARD"` 를 썼는데 그런 어휘가 없다 —
        #    `CommandSource` 는 AUTO·MANUAL·SYSTEM 셋이고 저장 제약
        #    `ck_device_commands_source` 도 같다. 즉 **운영이 만들 수 없는 값**이 스냅샷에
        #    박혀 있었다. 엔티티를 태우니 그 자리가 타입으로 막힌다.
        CommandLogsPageResult(
            items=[
                CommandLogResult.of(
                    DeviceCommand(
                        id=UUID("019700aa-0000-7000-8000-0000000000b1"),
                        aircon_id=UUID(AIRCON_ID),
                        node_id=UUID(IR_NODE_ID),
                        hub_id=UUID(HUB_ID),
                        member_id=UUID(MEMBER_ID),
                        command_type=CommandType.IR_SEND,
                        payload={"power": True, "temp": 24, "mode": 1},
                        source=CommandSource.MANUAL,
                        status=CommandStatus.ACKED,
                        sent_at=DT,
                        acked_at=DT,
                        created_at=DT,
                    ),
                    now=DT,
                )
            ],
            next_cursor=None,
        ),
    )

    assert_wire("dashboard_commands_logs", client.get(f"{BASE}/stores/{STORE_ID}/commands"))


def test_wire_dashboard_manual_control(wire_app, client):
    astub(
        wire_app,
        get_manual_control_usecase,
        ManualControlResult(
            control_request_id="019700aa-0000-7000-8000-0000000000c1",
            command_id="019700aa-0000-7000-8000-0000000000c2",
            status="PENDING",
        ),
    )

    response = client.post(
        f"{BASE}/stores/{STORE_ID}/commands",
        json={
            "aircon_id": AIRCON_ID,
            "power": "ON",
            "target_temp_c": 24.0,
            "mode": "COOL",
            "fan": "AUTO",
            "swing": None,
        },
    )

    assert_wire("dashboard_manual_control", response)


# ---------------------------------------------------------------------------
# aircon (success() 경로 — response_model 선언 자체가 없다)
# ---------------------------------------------------------------------------


def test_wire_dashboard_list_aircons(wire_app, client):
    stub(
        wire_app,
        get_list_aircons_with_nodes_usecase,
        [AirconWithNodesView(aircon=AIRCON, sensor_node=SENSOR_NODE, ir_node=IR_NODE)],
    )

    assert_wire("dashboard_list_aircons", client.get(f"{BASE}/stores/{STORE_ID}/aircons"))


def test_wire_dashboard_create_aircon(wire_app, client):
    stub(wire_app, get_create_aircon_usecase, AIRCON)

    response = client.post(
        f"{BASE}/stores/{STORE_ID}/aircons",
        json={
            "name": "홀 에어컨",
            "brand": "WINIA",
            "protocol": "TCL112AC",
            "rated_kw": 2.5,
            "model": None,
            "install_location": "1층 홀",
        },
    )

    # rated_kw는 도메인에서 Decimal — wire로 나갈 때 어떤 수 표현이 되는지 박제.
    assert_wire("dashboard_create_aircon", response)


def test_wire_dashboard_get_aircon_detail(wire_app, client):
    stub(
        wire_app,
        get_aircon_detail_usecase,
        AirconWithNodesView(aircon=AIRCON, sensor_node=SENSOR_NODE, ir_node=None),
    )

    response = client.get(f"{BASE}/stores/{STORE_ID}/aircons/{AIRCON_ID}")

    assert_wire("dashboard_get_aircon_detail", response)


def test_wire_dashboard_delete_aircon(wire_app, client):
    stub(wire_app, get_delete_aircon_usecase, 2)

    response = client.delete(f"{BASE}/stores/{STORE_ID}/aircons/{AIRCON_ID}")

    assert_wire("dashboard_delete_aircon", response)


def test_wire_dashboard_update_aircon(wire_app, client):
    stub(wire_app, get_update_aircon_usecase, AIRCON)

    response = client.patch(
        f"{BASE}/stores/{STORE_ID}/aircons/{AIRCON_ID}",
        json={"name": "홀 에어컨"},
    )

    assert_wire("dashboard_update_aircon", response)


def test_wire_dashboard_pair_nodes(wire_app, client):
    stub(wire_app, get_pair_nodes_with_aircon_usecase, None)

    response = client.patch(
        f"{BASE}/stores/{STORE_ID}/aircons/{AIRCON_ID}/nodes",
        json={
            "nodes": [
                {"node_type": "SENSOR_NODE", "node_id": SENSOR_NODE_ID},
                {"node_type": "IR_NODE", "node_id": IR_NODE_ID},
            ]
        },
    )

    assert_wire("dashboard_pair_nodes", response)


def test_wire_dashboard_unpair_node(wire_app, client):
    stub(wire_app, get_unpair_node_from_aircon_usecase, None)

    response = client.delete(f"{BASE}/stores/{STORE_ID}/aircons/{AIRCON_ID}/nodes/{SENSOR_NODE_ID}")

    assert_wire("dashboard_unpair_node", response)


# ---------------------------------------------------------------------------
# zone (success() 경로 — response_model 선언 자체가 없다)
#
# 유즈케이스가 없는 존을 스스로 404 로 접으므로 부재 갈래에 라우터 분기가 없다 —
# 여기서 박제하는 것은 성공 응답의 바이트뿐이다.
# ---------------------------------------------------------------------------

ZONE = Zone(
    id=ZONE_UUID,
    store_id=STORE_UUID,
    name="라운지",
    status="ACTIVE",
    created_at=DT,
    updated_at=DT2,
)


def test_wire_dashboard_list_zones(wire_app, client):
    # 목록 한 줄만 모드 배지를 든다 — 상세(`dashboard_get_zone_detail`)는 그 포트를 안 읽어
    # 모양이 갈린다. 이 스냅샷의 계약은 `operation_mode` 가 배열 원소마다 붙는 것과
    # `until` 이 필드 생략이 아니라 시각으로 나가는 것이다.
    #
    # 유즈케이스가 채운 값 — 존 대표 온도 · 지금 설정값 · 다음 전환의 시각·종류·설정 온도 — 을 **일부러
    # 먹인다.** 전부 점주 앱 갈래에만 실리기로 한 값이라, 여기 들어와도 응답 바이트가 안
    # 바뀌어야 한다.
    stub(
        wire_app,
        get_list_zones_usecase,
        ZoneListResult(
            items=[
                ZoneListItemResult(
                    zone=ZoneResult.of(ZONE),
                    aircons=[AirconDetailResult.of(AIRCON)],
                    operation_mode=ZoneModeBadgeResult(mode=OperationMode.MANUAL, effective_at=DT, until=DT2),
                    temperature_c=24.5,
                    setpoint_c=26,
                    next_switch_at=time(22, 0),
                    # 기본값(`OFF`)이 아닌 값을 먹인다 — 그래야 아래 `not in` 이 "애초에
                    # 안 실은" 것과 "실었는데 빠뜨렸다" 를 못 가르는 사고를 피한다.
                    schedule_kind=ScheduleKind.SETPOINT,
                    next_schedule_kind=ScheduleKind.SETPOINT,
                    next_setpoint_c=23,
                )
            ]
        ),
    )

    response = client.get(f"{BASE}/stores/{STORE_ID}/zones")

    assert_wire("dashboard_list_zones", response)
    assert "temperature_c" not in response.text
    assert "setpoint_c" not in response.text
    assert "next_switch_at" not in response.text
    assert "schedule_kind" not in response.text
    assert "next_schedule_kind" not in response.text
    assert "next_setpoint_c" not in response.text


def test_wire_dashboard_create_zone(wire_app, client):
    stub(wire_app, get_create_zone_usecase, ZoneResult.of(ZONE))

    response = client.post(f"{BASE}/stores/{STORE_ID}/zones", json={"name": "라운지"})

    assert_wire("dashboard_create_zone", response)


def test_wire_dashboard_get_zone_detail(wire_app, client):
    # 배정 0대인 존 — 빈 목록이 `null` 이 아니라 `[]` 로 나가는지가 이 스냅샷의 핵심이다.
    stub(wire_app, get_zone_detail_usecase, ZoneDetailResult(zone=ZoneResult.of(ZONE)))

    response = client.get(f"{BASE}/stores/{STORE_ID}/zones/{ZONE_ID}")

    assert_wire("dashboard_get_zone_detail", response)


def test_wire_dashboard_update_zone(wire_app, client):
    stub(wire_app, get_update_zone_usecase, ZoneResult.of(ZONE))

    response = client.patch(f"{BASE}/stores/{STORE_ID}/zones/{ZONE_ID}", json={"name": "라운지"})

    assert_wire("dashboard_update_zone", response)


def test_wire_dashboard_delete_zone(wire_app, client):
    stub(wire_app, get_delete_zone_usecase, None)

    response = client.delete(f"{BASE}/stores/{STORE_ID}/zones/{ZONE_ID}")

    assert_wire("dashboard_delete_zone", response)


# 배정·해제는 **한 대씩**이고 둘 다 `success()` 만 낸다 — 봉투의 `data` 가 `null` 이라는
# 것이 이 두 스냅샷의 계약이다(페어링 창구와 같은 모양). 유즈케이스가 갈렸으므로 대역도
# 둘이고, 각 클래스의 진입점이 `execute` 하나뿐이라 `StubUsecase` 로 충분하다.


def test_wire_dashboard_assign_zone_aircon(wire_app, client):
    stub(wire_app, get_assign_aircon_to_zone_usecase, None)

    response = client.put(f"{BASE}/stores/{STORE_ID}/zones/{ZONE_ID}/aircons/{AIRCON_ID}")

    assert_wire("dashboard_assign_zone_aircon", response)


def test_wire_dashboard_detach_zone_aircon(wire_app, client):
    stub(wire_app, get_detach_aircon_from_zone_usecase, None)

    response = client.delete(f"{BASE}/stores/{STORE_ID}/zones/{ZONE_ID}/aircons/{AIRCON_ID}")

    assert_wire("dashboard_detach_zone_aircon", response)


# 시간표는 조회·저장이 **같은 봉투**를 낸다 — 저장 응답이 저장된 것을 그대로 되비춘다.
# 두 스냅샷의 계약은 `at` 이 `"07:00:00"` 문자열로 나가는 것과 끄기 전환점의 `setpoint_c`
# 가 필드 생략이 아니라 `null` 이라는 것이다.
#
# NOTE **저장은 `PATCH` + `{"ops": [...]}` 다**(2026-08-24). 통짜 교체(`PUT` + `entries`)가
# 아니라 전환점 하나씩 세우고 고치고 지운다 — 그런데도 **응답 봉투는 안 바뀐다**: 한 점을
# 지우면 앞 구간이 늘어나므로 편집만 되비추면 화면이 이웃 구간의 뜻을 다시 계산해야 한다.
# 그래서 저장 응답은 여전히 그 존의 전환점 전량이고, 두 스냅샷이 같은 모양인 것이 정상이다.

ZONE_SCHEDULE = ZoneScheduleResult(
    zone_id=ZONE_UUID,
    entries=[
        # 메모는 점주 앱이 적지만 시간표를 내는 유즈케이스가 하나라 이 갈래에도 실린다.
        ZoneScheduleEntryResult(
            iso_weekday=1,
            at=time(7, 0),
            kind=ScheduleKind.SETPOINT,
            setpoint_c=23,
            memo="점심 손님 몰릴 때라 1도 낮춤",
        ),
        ZoneScheduleEntryResult(
            iso_weekday=1, at=time(20, 0), kind=ScheduleKind.OFF, setpoint_c=None, memo=None
        ),
    ],
)


def test_wire_dashboard_get_zone_schedule(wire_app, client):
    stub(wire_app, get_zone_schedule_usecase, ZONE_SCHEDULE)

    response = client.get(f"{BASE}/stores/{STORE_ID}/zones/{ZONE_ID}/schedule")

    assert_wire("dashboard_get_zone_schedule", response)


def test_wire_dashboard_get_zone_schedule_with_a_rule(wire_app, client):
    """`rule` 이 `null` 이 아니라 실제 값으로 나가는 자리 — 기존 다섯 스냅샷은 전부
    `"rule": null` 이라, 여기서 조건 목록이 그대로 실리는 것을 새 스냅샷으로 잡아 둔다
    (기존 스냅샷은 덮지 않고 케이스를 하나 더한다)."""
    stub(
        wire_app,
        get_zone_schedule_usecase,
        ZoneScheduleResult(
            zone_id=ZONE_UUID,
            entries=[
                ZoneScheduleEntryResult(
                    iso_weekday=1,
                    at=time(13, 0),
                    kind=ScheduleKind.RULE,
                    setpoint_c=None,
                    rule=ZoneScheduleRule(
                        rules=[
                            RuleCondition(
                                id="hot",
                                comparison=RuleComparison.AT_LEAST,
                                threshold_c=28,
                                action=RuleAction.SETPOINT,
                                setpoint_c=24,
                            ),
                            RuleCondition(
                                id="cool-enough",
                                comparison=RuleComparison.AT_MOST,
                                threshold_c=26,
                                action=RuleAction.OFF,
                                setpoint_c=None,
                            ),
                        ]
                    ),
                    memo=None,
                ),
            ],
        ),
    )

    response = client.get(f"{BASE}/stores/{STORE_ID}/zones/{ZONE_ID}/schedule")

    assert_wire("dashboard_get_zone_schedule_with_rule", response)


def test_wire_dashboard_save_zone_schedule(wire_app, client):
    """편집 셋(세우기·옮기기·지우기)이 한 요청으로 간다 — 그래도 응답은 시간표 전량이다."""
    stub(wire_app, get_save_zone_schedule_usecase, ZONE_SCHEDULE)

    response = client.patch(
        f"{BASE}/stores/{STORE_ID}/zones/{ZONE_ID}/schedule",
        json={
            "ops": [
                {"op": "CREATE", "iso_weekday": 1, "at": "07:00", "setpoint_c": 23},
                # 시각을 옮기면서 값도 바꾸는 편집 — 지우고 다시 세우지 않는다.
                {"op": "UPDATE", "iso_weekday": 1, "at": "16:00", "to_at": "15:50", "setpoint_c": 24},
                {"op": "DELETE", "iso_weekday": 1, "at": "20:00"},
            ]
        },
    )

    assert_wire("dashboard_save_zone_schedule", response)


# 추적 목록의 계약은 **좌표 네 칸이 다 나가는 것**이다(2026-08-24). 한쪽이 통째로 `null` 인
# 것이 생성(`before_*` 없음)·삭제(`after_*` 없음)이고 둘 다 있고 다른 것이 이동(`MOVED`)이라,
# 화면은 그 넷을 보고서야 *"어디서 어디로"* 를 그린다. 아래 세 줄이 그 갈래 셋을 든다.

ZONE_SCHEDULE_CHANGES = ZoneScheduleChangesPageResult(
    items=[
        # 값만 바뀐 줄 — 좌표 두 벌이 같다.
        ZoneScheduleChangeResult(
            id=UUID("019700aa-0000-7000-8000-000000000061"),
            group_id=UUID("019700aa-0000-7000-8000-000000000051"),
            zone_id=ZONE_UUID,
            zone_name="1층 홀",
            before_iso_weekday=1,
            before_at=time(7, 0),
            after_iso_weekday=1,
            after_at=time(7, 0),
            kind=ScheduleChangeKind.UPDATED,
            before_c=23,
            after_c=24,
            cause=ScheduleChangeCause.FEEDBACK,
            actor_member_id=MEMBER_UUID,
            actor_name="김사장",
            created_at=DT,
        ),
        # 옮겨진 줄 — 좌표 두 벌이 다르고 값도 함께 바뀌었다.
        ZoneScheduleChangeResult(
            id=UUID("019700aa-0000-7000-8000-000000000063"),
            group_id=UUID("019700aa-0000-7000-8000-000000000051"),
            zone_id=ZONE_UUID,
            zone_name="1층 홀",
            before_iso_weekday=1,
            before_at=time(16, 0),
            after_iso_weekday=1,
            after_at=time(15, 50),
            kind=ScheduleChangeKind.MOVED,
            before_c=23,
            after_c=24,
            cause=ScheduleChangeCause.OPERATOR,
            actor_member_id=MEMBER_UUID,
            actor_name="김사장",
            created_at=DT,
        ),
        # 존이 지워진 이력 — 이름 둘이 비어도 목록에서 안 빠진다. 지워진 전환점이라
        # `after_*` 가 통째로 비고, 그 빈 칸이 곧 `DELETED` 다.
        ZoneScheduleChangeResult(
            id=UUID("019700aa-0000-7000-8000-000000000062"),
            group_id=UUID("019700aa-0000-7000-8000-000000000052"),
            before_iso_weekday=6,
            before_at=time(10, 0),
            kind=ScheduleChangeKind.DELETED,
            before_c=23,
            cause=ScheduleChangeCause.OPERATOR,
            created_at=DT2,
        ),
    ],
    next_cursor="eyJjcmVhdGVkX2F0IjogIjIwMjYtMDctMDJUMDM6MDQ6MDUrMDA6MDAifQ==",
)


def test_wire_dashboard_list_zone_schedule_changes(wire_app, client):
    stub(wire_app, get_list_zone_schedule_changes_usecase, ZONE_SCHEDULE_CHANGES)

    response = client.get(f"{BASE}/stores/{STORE_ID}/schedule-changes")

    assert_wire("dashboard_list_zone_schedule_changes", response)


# ---------------------------------------------------------------------------
# invitations
# ---------------------------------------------------------------------------


def test_wire_dashboard_issue_store_invitation(wire_app, client):
    stub(
        wire_app,
        get_create_store_invitation_usecase,
        StoreInvitationIssuedResult(
            store_id=STORE_UUID,
            connection_key="ABCD1234",
            invite_role=StoreRole.OWNER,
            expires_at=DT2,
        ),
    )

    response = client.post(f"{BASE}/stores/{STORE_ID}/invitations")

    assert_wire("dashboard_issue_store_invitation", response)


def test_wire_dashboard_revoke_store_invitation(wire_app, client):
    stub(
        wire_app,
        get_revoke_store_invitation_usecase,
        StoreInvitationRevokedResult(store_id=STORE_UUID, invite_role=StoreRole.OWNER, revoked_count=1),
    )

    response = client.delete(f"{BASE}/stores/{STORE_ID}/invitations")

    assert_wire("dashboard_revoke_store_invitation", response)


# ---------------------------------------------------------------------------
# hubs / nodes
# ---------------------------------------------------------------------------


def test_wire_dashboard_list_hubs(wire_app, client):
    stub(wire_app, get_list_hubs_usecase, [HUB])

    assert_wire("dashboard_list_hubs", client.get(f"{BASE}/stores/{STORE_ID}/hubs"))


def test_wire_dashboard_assign_hub(wire_app, client):
    stub(wire_app, get_assign_hub_usecase, HUB)

    response = client.post(
        f"{BASE}/stores/{STORE_ID}/hubs",
        json={"mac_address": "AA:BB:CC:DD:EE:01", "name": "데모 허브"},
    )

    assert_wire("dashboard_assign_hub", response)


def test_wire_dashboard_get_hub_detail(wire_app, client):
    stub(wire_app, get_hub_detail_usecase, HubWithNodesView(hub=HUB, nodes=[SENSOR_NODE, IR_NODE]))

    response = client.get(f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}")

    assert_wire("dashboard_get_hub_detail", response)


def test_wire_dashboard_unassign_hub(wire_app, client):
    stub(wire_app, get_unassign_hub_usecase, 2)

    response = client.delete(f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}")

    assert_wire("dashboard_unassign_hub", response)


def test_wire_dashboard_place_node_on_hub(wire_app, client):
    astub(
        wire_app,
        get_place_node_on_hub_usecase,
        PlaceNodeOnHubResult(
            node=NodeDetailResult.of(SENSOR_NODE),
            whitelist=HubWhitelistPublication(revision=1758434561, request_id=1758434561, published=True),
        ),
    )

    response = client.post(
        f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes",
        json={"mac_address": "AA:BB:CC:DD:EE:11"},
    )

    assert_wire("dashboard_place_node_on_hub", response)


def test_wire_dashboard_place_node_on_hub_moved(wire_app, client):
    """이동 응답 하나를 계약으로 고정한다.

    `moved_from_hub_id`·`moved_from_whitelist` 가 실제로 wire 에 실리는지를 이
    스냅샷이 재는 유일한 자리다 — 이동이 아닌 배치 스냅샷(위)은 둘 다 `null` 이라
    필드 존재만 잡고 값은 못 잡는다.
    """
    astub(
        wire_app,
        get_place_node_on_hub_usecase,
        PlaceNodeOnHubResult(
            node=NodeDetailResult.of(SENSOR_NODE),
            whitelist=HubWhitelistPublication(revision=1758434561, request_id=1758434561, published=True),
            moved_from_hub_id=OLD_HUB_UUID,
            moved_from_whitelist=HubWhitelistPublication(
                revision=1758434561, request_id=1758434561, published=True
            ),
        ),
    )

    response = client.post(
        f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes",
        json={"mac_address": "AA:BB:CC:DD:EE:11"},
    )

    assert_wire("dashboard_place_node_on_hub_moved", response)


def test_wire_dashboard_unplace_node_from_hub(wire_app, client):
    astub(
        wire_app,
        get_unplace_node_from_hub_usecase,
        UnplaceNodeFromHubResult(
            node_id=SENSOR_NODE_UUID,
            unpaired_aircon_id=AIRCON_UUID,
            whitelist=HubWhitelistPublication(revision=1758434599, request_id=1758434599, published=True),
        ),
    )

    response = client.delete(f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/nodes/{SENSOR_NODE_ID}")

    assert_wire("dashboard_unplace_node_from_hub", response)


def test_wire_dashboard_sync_hub_whitelist(wire_app, client):
    astub(
        wire_app,
        get_sync_hub_whitelist_usecase,
        SyncHubWhitelistResult(
            hub_id=HUB_UUID,
            whitelist=HubWhitelistPublication(revision=1758434561, request_id=1758434561, published=True),
        ),
    )

    response = client.post(f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/whitelist/sync")

    assert_wire("dashboard_sync_hub_whitelist", response)


def test_wire_dashboard_get_hub_whitelist(wire_app, client):
    stub(
        wire_app,
        get_get_hub_whitelist_usecase,
        GetHubWhitelistResult(
            hub_id=HUB_UUID,
            desired=HubWhitelistDesired(addresses=("44:b1:76:17:0d:2a",), count=1, limit=12),
            reported={
                "phase": "applied_saved",
                "applied_addresses": ["44:b1:76:17:0d:2a"],
                "capacity": 12,
                "observed_at": DT,
            },
            in_sync=True,
        ),
    )

    response = client.get(f"{BASE}/stores/{STORE_ID}/hubs/{HUB_ID}/whitelist")

    assert_wire("dashboard_get_hub_whitelist", response)


def test_wire_dashboard_list_unassigned_nodes(wire_app, client):
    unassigned = SENSOR_NODE.model_copy(update={"aircon_id": None})
    stub(wire_app, get_list_unassigned_nodes_usecase, [unassigned])

    response = client.get(f"{BASE}/stores/{STORE_ID}/nodes/unassigned")

    assert_wire("dashboard_list_unassigned_nodes", response)


def test_wire_dashboard_list_unassigned_hubs(wire_app, client):
    unassigned = HUB.model_copy(
        update={"store_id": None, "status": DeviceStatus.PROVISIONING, "node_count": 0}
    )
    stub(wire_app, get_list_unassigned_hubs_usecase, [unassigned])

    assert_wire("dashboard_list_unassigned_hubs", client.get(f"{BASE}/hubs/unassigned"))


# ---------------------------------------------------------------------------
# 기기 대장(devices)
# ---------------------------------------------------------------------------


def test_wire_dashboard_register_device(wire_app, client):
    stub(wire_app, get_register_device_usecase, DeviceResult.of(DEVICE))

    response = client.post(
        f"{BASE}/devices",
        json={
            "mac_address": "aabbccddee01",
            "device_type": "HUB",
            "serial_no": None,
            "model": "TEMPIO-H1",
            "firmware_version": None,
            "note": "창고 3번 선반",
        },
    )

    # 등록 직후엔 배치가 없다 — `store_id`·`store_name` 이 null 로 나가는 것을 박제한다.
    assert_wire("dashboard_register_device", response)


def test_wire_dashboard_list_devices(wire_app, client):
    stub(
        wire_app,
        get_list_devices_usecase,
        DeviceListResult(
            items=[DeviceResult.of(DEVICE, store_id=STORE_UUID, store_name="본죽 안양성원점")],
            total=1,
        ),
    )

    # 배열이 아니라 `{items, total}` 봉투로 나가는 것이 계약이다(설계 결정 D8).
    assert_wire("dashboard_list_devices", client.get(f"{BASE}/devices"))


def test_wire_dashboard_update_device(wire_app, client):
    stub(
        wire_app,
        get_update_device_usecase,
        DeviceUpdatedResult(device=DeviceResult.of(DEVICE.model_copy(update={"note": "2026-08 회수"}))),
    )

    response = client.patch(f"{BASE}/devices/aabbccddee01", json={"note": "2026-08 회수"})

    # 메모 수정에는 끊긴 페어링이 없다 — `unpaired_from` 이 null 로 나가는 것을 박제한다.
    assert_wire("dashboard_update_device", response)


def test_wire_dashboard_convert_device(wire_app, client):
    stub(
        wire_app,
        get_update_device_usecase,
        DeviceUpdatedResult(device=DeviceResult.of(NODE_DEVICE), unpaired_from=AIRCON_UUID),
    )

    response = client.patch(f"{BASE}/devices/aabbccddee02", json={"device_type": "IR_NODE"})

    # 전환은 페어링을 끊는다 — 그 사실이 응답에 실리는 것이 계약이다(설계 제약 C6).
    assert_wire("dashboard_convert_device", response)


def test_wire_dashboard_delete_device(wire_app, client):
    stub(wire_app, get_delete_device_usecase, None)

    # 지운 물건의 값을 안 싣는다 — `data` 가 null 인 봉투를 박제한다.
    assert_wire("dashboard_delete_device", client.delete(f"{BASE}/devices/aabbccddee01"))


def test_wire_dashboard_retire_device(wire_app, client):
    stub(wire_app, get_retire_device_usecase, DeviceResult.of(DEVICE.model_copy(update={"retired_at": DT2})))

    assert_wire("dashboard_retire_device", client.post(f"{BASE}/devices/aabbccddee01/retire"))


def test_wire_dashboard_restore_device(wire_app, client):
    stub(wire_app, get_restore_device_usecase, DeviceResult.of(DEVICE))

    # 되살림은 `retired_at` 만 지운다 — 배치 자리 둘은 그대로 null 이다.
    assert_wire("dashboard_restore_device", client.delete(f"{BASE}/devices/aabbccddee01/retire"))


# ---------------------------------------------------------------------------
# work orders
# ---------------------------------------------------------------------------


def test_wire_dashboard_create_work_order(wire_app, client):
    stub(wire_app, get_create_work_order_usecase, WorkOrderDetailResult.of(WORK_ORDER_DETAIL))

    response = client.post(
        f"{BASE}/stores/{STORE_ID}/work-orders",
        json={
            "installer_name": "김기사",
            "installer_phone": "010-0000-0000",
            "scheduled_date": "2026-07-10",
            "note": "1층 홀 설치",
            "hub_ids": [HUB_ID],
            "node_ids": [],
        },
    )

    assert_wire("dashboard_create_work_order", response)


def test_wire_dashboard_list_work_orders(wire_app, client):
    stub(
        wire_app,
        get_list_work_orders_usecase,
        [
            WorkOrderSummaryResult.of(
                WorkOrderSummaryView(
                    id=WORK_ORDER_UUID,
                    store_id=STORE_UUID,
                    installer_name="김기사",
                    installer_phone="010-0000-0000",
                    scheduled_date=date(2026, 7, 10),
                    status="SCHEDULED",
                    note="1층 홀 설치",
                    completed_at=None,
                    canceled_at=None,
                    created_at=DT,
                    store_name="본죽 안양성원점",
                    device_count=1,
                )
            )
        ],
    )

    assert_wire("dashboard_list_work_orders", client.get(f"{BASE}/work-orders"))


def test_wire_dashboard_get_work_order_detail(wire_app, client):
    stub(wire_app, get_work_order_detail_usecase, WorkOrderDetailResult.of(WORK_ORDER_DETAIL))

    assert_wire("dashboard_get_work_order_detail", client.get(f"{BASE}/work-orders/{WORK_ORDER_ID}"))


def test_wire_dashboard_complete_work_order(wire_app, client):
    completed = WORK_ORDER_DETAIL.model_copy(update={"status": "COMPLETED", "completed_at": DT2})
    stub(
        wire_app,
        get_complete_work_order_usecase,
        WorkOrderCloseResult(
            outcome="OK",
            work_order=WorkOrderDetailResult.of(completed),
            store_status="ACTIVE",
        ),
    )

    response = client.post(f"{BASE}/work-orders/{WORK_ORDER_ID}/complete")

    # 라우터가 CloseResult 통째로 내보낸다 — outcome/store_status가 wire에 노출된다.
    assert_wire("dashboard_complete_work_order", response)


def test_wire_dashboard_cancel_work_order(wire_app, client):
    canceled = WORK_ORDER_DETAIL.model_copy(update={"status": "CANCELED", "canceled_at": DT2})
    stub(
        wire_app,
        get_cancel_work_order_usecase,
        WorkOrderCloseResult(
            outcome="OK",
            work_order=WorkOrderDetailResult.of(canceled),
            store_status=None,
        ),
    )

    response = client.post(f"{BASE}/work-orders/{WORK_ORDER_ID}/cancel")

    assert_wire("dashboard_cancel_work_order", response)


# ---------------------------------------------------------------------------
# schedule / control status
# ---------------------------------------------------------------------------


def test_wire_dashboard_get_store_schedule(wire_app, client):
    stub(wire_app, get_get_store_schedule_usecase, SCHEDULE)

    assert_wire("dashboard_get_store_schedule", client.get(f"{BASE}/stores/{STORE_ID}/schedule"))


def test_wire_dashboard_save_store_schedule(wire_app, client):
    stub(wire_app, get_save_store_schedule_usecase, SCHEDULE)

    response = client.put(
        f"{BASE}/stores/{STORE_ID}/schedule",
        json={
            "operating": {
                "hours": [{"days": [1, 2, 3, 4, 5], "open": "09:00", "close": "22:00"}],
                "special_days": [{"date": "2026-07-15", "kind": "closed", "label": "정기휴무"}],
                "closed_on_holidays": True,
            },
            "temperature": {
                "default_c": 24.0,
                "peaks": [{"start": "12:00", "end": "14:00", "target_c": 23.0}],
            },
        },
    )

    assert_wire("dashboard_save_store_schedule", response)


def test_wire_dashboard_get_control_status(wire_app, client):
    stub(
        wire_app,
        get_get_control_status_usecase,
        ControlStatusResult(
            phase="controlling",
            aircons=[
                {"name": "1층 홀", "temp": 25.5, "stale": False, "measured_at": DT.isoformat()},
                # 묵은 에어컨도 나간다 — 사라지면 화면이 "에어컨이 없다"로 읽는다.
                {"name": "주방", "temp": 30.0, "stale": True, "measured_at": DT.isoformat()},
            ],
        ),
    )

    assert_wire("dashboard_get_control_status", client.get(f"{BASE}/stores/{STORE_ID}/control"))


# ---------------------------------------------------------------------------
# 에러 응답 (대표 케이스)
# ---------------------------------------------------------------------------


def test_wire_dashboard_store_not_found_error(wire_app, client):
    stub(
        wire_app,
        get_dashboard_store_detail_usecase,
        raises=AppException(StoreErrorCode.STORE_NOT_FOUND),
    )

    response = client.get(f"{BASE}/stores/{STORE_ID}")

    assert_wire("dashboard_store_not_found", response, status_code=404)


def test_wire_dashboard_aircon_not_found_error(wire_app, client):
    # 라우터가 None을 받고 스스로 AppException을 올리는 경로.
    stub(wire_app, get_aircon_detail_usecase, None)

    response = client.get(f"{BASE}/stores/{STORE_ID}/aircons/{AIRCON_ID}")

    assert_wire("dashboard_aircon_not_found", response, status_code=404)


def test_wire_dashboard_create_aircon_name_taken_error(wire_app, client):
    # halt 회귀 안전망: postgres_aircon_repository.create가 uq_aircons_store_id_name
    # 위반을 DASHBOARD_AIRCON_NAME_TAKEN(409)으로 승격하는 경로 — 코드 이름 자체가 응답 계약.
    stub(
        wire_app,
        get_create_aircon_usecase,
        raises=AppException(
            DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN,
            detail="이미 매장에서 사용 중인 에어컨 이름입니다: 홀 에어컨",
        ),
    )

    response = client.post(
        f"{BASE}/stores/{STORE_ID}/aircons",
        json={
            "name": "홀 에어컨",
            "brand": "WINIA",
            "protocol": "TCL112AC",
            "rated_kw": 2.5,
            "model": None,
            "install_location": "1층 홀",
        },
    )

    assert_wire("dashboard_create_aircon_name_taken", response, status_code=409)


def test_wire_dashboard_update_aircon_name_taken_error(wire_app, client):
    # halt 회귀 안전망: postgres_aircon_repository.update도 같은 위반을 같은
    # 코드(DASHBOARD_AIRCON_NAME_TAKEN)로 승격해야 한다 — rename 경로 전용 스냅샷.
    stub(
        wire_app,
        get_update_aircon_usecase,
        raises=AppException(
            DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN,
            detail="이미 매장에서 사용 중인 에어컨 이름입니다: 홀 에어컨",
        ),
    )

    response = client.patch(
        f"{BASE}/stores/{STORE_ID}/aircons/{AIRCON_ID}",
        json={"name": "홀 에어컨"},
    )

    assert_wire("dashboard_update_aircon_name_taken", response, status_code=409)


def test_wire_dashboard_manual_control_aircon_not_found_error(wire_app, client):
    # halt 회귀 안전망: 존재하지 않는 제어 대상은 DASHBOARD_AIRCON_NOT_FOUND(404)여야 한다 —
    # 미커밋 변경이 이 이름을 AIRCON_CONTROL_TARGET_NOT_FOUND로 바꿔 계약을 깼던 자리.
    astub(
        wire_app,
        get_manual_control_usecase,
        raises=AppException(DeviceErrorCode.DASHBOARD_AIRCON_NOT_FOUND),
    )

    response = client.post(
        f"{BASE}/stores/{STORE_ID}/commands",
        json={
            "aircon_id": AIRCON_ID,
            "power": "ON",
            "target_temp_c": 24.0,
            "mode": "COOL",
            "fan": "AUTO",
            "swing": None,
        },
    )

    assert_wire("dashboard_manual_control_aircon_not_found", response, status_code=404)


def test_wire_dashboard_sensor_reading_logs_store_not_found_error(wire_app, client):
    # halt 회귀 안전망: 매장 부재는 STORE_NOT_FOUND(404)로 응답해야 한다 —
    # 미커밋 변경이 이 이름을 (채널 어휘 없는) STORE_NOT_FOUND로 바꿔 계약을 깼던 자리.
    stub(
        wire_app,
        get_dashboard_sensor_reading_logs_usecase,
        raises=AppException(StoreErrorCode.STORE_NOT_FOUND),
    )

    response = client.get(f"{BASE}/stores/{STORE_ID}/readings")

    assert_wire("dashboard_sensor_reading_logs_store_not_found", response, status_code=404)


def test_wire_dashboard_commands_logs_store_not_found_error(wire_app, client):
    # halt 회귀 안전망: GET .../commands도 같은 매장부재 코드(STORE_NOT_FOUND)를 낸다.
    stub(
        wire_app,
        get_dashboard_commands_logs_usecase,
        raises=AppException(StoreErrorCode.STORE_NOT_FOUND),
    )

    response = client.get(f"{BASE}/stores/{STORE_ID}/commands")

    assert_wire("dashboard_commands_logs_store_not_found", response, status_code=404)


def test_wire_dashboard_path_uuid_validation_error(wire_app, client):
    # UUID를 요구하는 path 파라미터에 비-UUID를 넣으면 422 envelope.
    # 유스케이스 provider도 덮는다 — FastAPI가 path 검증 실패와 무관하게 Depends를
    # 먼저 해석하므로, 안 덮으면 컨테이너 부재 500이 422를 가린다.
    stub(wire_app, get_list_aircons_with_nodes_usecase, [])

    response = client.get(f"{BASE}/stores/not-a-uuid/aircons")

    assert_wire("dashboard_path_uuid_validation_error", response, status_code=422)


def test_wire_dashboard_save_zone_schedule_kind_required_error(wire_app, client):
    # 종류를 안 실은 UPDATE 가 값 모양에서 추론할 수 없는 종류의 전환점을 가리켰을 때의 409.
    stub(
        wire_app,
        get_save_zone_schedule_usecase,
        raises=AppException(
            ZoneErrorCode.ZONE_SCHEDULE_KIND_REQUIRED,
            detail="1요일 12:00:00: 이 전환점은 종류를 함께 보내야 고칠 수 있습니다",
        ),
    )

    response = client.patch(
        f"{BASE}/stores/{STORE_ID}/zones/{ZONE_ID}/schedule",
        json={"ops": [{"op": "UPDATE", "iso_weekday": 1, "at": "12:00"}]},
    )

    assert_wire("dashboard_save_zone_schedule_kind_required", response, status_code=409)
