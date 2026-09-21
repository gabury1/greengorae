"""대시보드(관리자) HTTP 인바운드 어댑터 (/dashboard/*).

목적: 관리자 콘솔이 쓰는 회원·매장·존·에어컨·허브·노드·설치작업·스케줄·제어 상태
API 를 받아 해당 유스케이스 호출로 번역한다.
핵심 책임: 라우팅·요청 파싱·경로 파라미터 형식 검증만 담당한다. 유스케이스가
낸 Result 를 응답 모양으로 선언해 통과시키며, 업무 판정은 하나도 지지 않는다.
주요 협력자: app.core.application 의 대시보드 유스케이스 전반, inbound DTO
(dto.dashboard_request/dto.dashboard_response), app.common.dependencies 의
DI 팩토리, DashboardSession(관리자 인가).
"""

from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Security

from app.common.authorization import forbid_self_target
from app.common.error import AppException, MemberErrorCode
from app.common.dependencies import (
    get_archive_dashboard_membership_usecase,
    get_aircon_detail_usecase,
    get_cancel_work_order_usecase,
    get_complete_work_order_usecase,
    get_create_aircon_usecase,
    get_create_dashboard_membership_usecase,
    get_create_store_invitation_usecase,
    get_create_store_usecase,
    get_create_work_order_usecase,
    get_dashboard_admin_session,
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
    get_list_zone_schedule_changes_usecase,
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
    get_zone_schedule_usecase,
)
from app.core.application.device.device.list_devices_usecase import DeviceListResult
from app.core.application.device.device.update_device_usecase import DeviceUpdatedResult
from app.core.application.device.result.command_log_result import CommandLogsPageResult
from app.core.application.device.result.device_result import DeviceResult
from app.core.application.device.result.sensor_reading_log_result import SensorReadingLogsPageResult
from app.common.response import success
from app.core.adapters.inbound.dto.dashboard_request import (
    CreateAirconRequest,
    CreateDashboardMembershipRequest,
    CreateStoreRequest,
    CreateWorkOrderRequest,
    ManualControlRequest,
    PairNodesRequest,
    MacPath,
    RegisterDeviceRequest,
    UpdateDeviceRequest,
    AssignHubRequest,
    PlaceNodeOnHubRequest,
    StoreScheduleRequest,
    TransferStoreOwnerRequest,
    CreateZoneRequest,
    SaveZoneScheduleRequest,
    UpdateAirconRequest,
    UpdateDashboardMembershipRequest,
    UpdateDashboardMemberRequest,
    UpdateZoneRequest,
)
from app.core.adapters.inbound.zone_schedule_ops import build_zone_schedule_ops

# Result 는 배럴로 재수출하지 않는다 — 그 usecase 곁의 라우터만 응답 모양으로 쓴다.
from app.core.application.insights.list_zone_schedule_changes_usecase import (
    ListZoneScheduleChangesUsecase,
    ZoneScheduleChangesPageResult,
)
from app.core.application.store.schedule.result.store_schedule_result import StoreScheduleResult
from app.core.application.store.store.get_store_detail_usecase import StoreDetailResult
from app.core.application.store.store.create_store_usecase import StoreCreatedResult
from app.core.application.store.store.list_stores_usecase import StoreListResult
from app.core.adapters.inbound.dto.dashboard_response import (
    ManualControlResponse,
    SuccessResponse,
)
from app.core.application.control.get_control_status_usecase import ControlStatusResult
from app.core.application import (
    CreateStoreUsecase,
    GetCommandsLogsUsecase,
    GetControlStatusUsecase,
    GetSensorReadingLogsUsecase,
    GetStoreDetailUsecase,
    GetStoreScheduleUsecase,
    ListStoresUsecase,
    ManualControlUsecase,
    SaveStoreScheduleUsecase,
)
from app.core.application import (
    ArchiveMembershipUsecase,
    CancelWorkOrderUsecase,
    CompleteWorkOrderUsecase,
    CreateAirconUsecase,
    CreateMembershipUsecase,
    CreateStoreInvitationUsecase,
    CreateWorkOrderUsecase,
    GetWorkOrderDetailUsecase,
    ListWorkOrdersUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetMemberUsecase,
    GetHubDetailUsecase,
    ListAirconsWithNodesUsecase,
    ListMembershipsUsecase,
    ListMembersUsecase,
    ListDevicesUsecase,
    ListHubsUsecase,
    ListUnassignedNodesUsecase,
    ListUnassignedHubsUsecase,
    PairNodesWithAirconUsecase,
    DeleteDeviceUsecase,
    RegisterDeviceUsecase,
    RestoreDeviceUsecase,
    RetireDeviceUsecase,
    UpdateDeviceUsecase,
    AssignHubUsecase,
    PlaceNodeOnHubUsecase,
    UnplaceNodeFromHubUsecase,
    SyncHubWhitelistUsecase,
    GetHubWhitelistUsecase,
    RevokeStoreInvitationUsecase,
    SuspendMemberUsecase,
    TransferStoreOwnerUsecase,
    UnpairNodeFromAirconUsecase,
    UnassignHubUsecase,
    UpdateAirconUsecase,
    UpdateMembershipUsecase,
    UpdateMemberUsecase,
    AssignAirconToZoneUsecase,
    CreateZoneUsecase,
    DeleteZoneUsecase,
    DetachAirconFromZoneUsecase,
    GetZoneDetailUsecase,
    GetZoneScheduleUsecase,
    ListZonesUsecase,
    SaveZoneScheduleUsecase,
    UpdateZoneUsecase,
)
from app.core.application.member.result.member_detail_result import MemberDetailResult
from app.core.application.member.list_members_usecase import MemberListResult
from app.core.application.membership.create_store_invitation_usecase import StoreInvitationIssuedResult
from app.core.application.membership.result.membership_result import MembershipResult
from app.core.application.membership.revoke_store_invitation_usecase import StoreInvitationRevokedResult
from app.core.application.membership.transfer_store_owner_usecase import OwnerTransferResult
from app.core.application.ops.result.work_order_detail_result import WorkOrderDetailResult
from app.core.application.ops.result.work_order_close_result import WorkOrderCloseResult

# 목록 요약은 돌려주는 usecase 가 하나뿐이라 그 파일 안에 산다(Result 규율의 "자리").
from app.core.application.ops.list_work_orders_usecase import WorkOrderSummaryResult
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.values.node_pairing import NodePairing
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.ports.external.dashboard_auth import DashboardSession

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@dashboard_router.get("/users", response_model=SuccessResponse[MemberListResult])
def list_dashboard_users(
    q: Optional[str] = Query(default=None, max_length=200),
    status: Optional[Literal["active", "suspended"]] = Query(default=None),
    store_id: Optional[UUID] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListMembersUsecase = Depends(get_list_dashboard_members_usecase),
):
    # 유즈케이스가 낸 Result 를 옮겨 담지 않고 그대로 통과시킨다 — 어댑터에 따로 응답
    # 타입을 두면 같은 모양이 두 벌이 되고 여기가 필드를 베끼는 일만 하게 된다.
    return SuccessResponse(data=usecase.execute(query=q, status=status, store_id=store_id, limit=limit))


@dashboard_router.post("/users", status_code=501, include_in_schema=False)
def create_dashboard_user(
    _admin: DashboardSession = Security(get_dashboard_admin_session),
):
    """회원 생성 창구 — 닫혀 있다. 모든 요청을 501 로 거절한다.

    TODO **관리자 계정 등록 방식을 정하고 이 창구를 다시 연다.** 선행 결정이 있어 지금
    막아 두었을 뿐, 없애기로 한 기능이 아니다. 결정이 나면 아래 "다시 열 때"를 따른다.

    **서비스는 회원을 만들어주지 않는다.** 정식 경로는 모바일 소셜 로그인(자가 가입)과
    초대 코드 합류다. 이 창구는 사실상 관리자 계정 seed 용으로만 쓰였는데(프로덕션에서
    이 경로로 만들어진 일반 회원 0명, 2026-07-28 실측), 그 설계가 정해지기 전까지 안 쓰는
    기능에 힘을 쓰지 않기로 했다(은수 판단).

    라우트를 지우지 않고 남겨 둔 이유는 **404 와 구별하기 위해서다.** 404 는 "경로가 틀렸나"를
    의심하게 만들지만 501 은 "서버가 아직 이 기능을 안 만들었다"를 분명히 말한다. 요청 본문도
    받지 않는다 — 받으면 잘못된 페이로드가 422 로 먼저 떨어져 닫혔다는 사실이 가려진다.

    다시 열 때: 관리자 계정 등록 방식을 먼저 정한다. 지금처럼 회원 행을 미리 만들어 가짜
    신원(`pending:<email>`)을 심는 대신, 관리자 이메일 allowlist 를 두고 첫 로그인 때 진짜
    신원으로 세우는 쪽이 위조가 없다. **wire 스냅샷도 함께 되살려야 한다** — 닫으면서
    `assert_wire` 를 상태코드 단언으로 바꿨고 스냅샷 파일은 지웠다.
    """
    raise AppException(MemberErrorCode.MEMBER_CREATE_NOT_IMPLEMENTED)


@dashboard_router.get("/users/{member_id}", response_model=SuccessResponse[MemberDetailResult])
def get_dashboard_user(
    member_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetMemberUsecase = Depends(get_dashboard_user_usecase),
):
    return SuccessResponse(data=usecase.execute(member_id=member_id))


@dashboard_router.patch("/users/{member_id}", response_model=SuccessResponse[MemberDetailResult])
def update_dashboard_user(
    member_id: UUID,
    req: UpdateDashboardMemberRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: UpdateMemberUsecase = Depends(get_update_dashboard_member_usecase),
):
    # `exclude_unset` 이라 **안 보낸 키는 아예 없다** — 유스케이스 기본값(`NOT_SENT`)이 그대로
    # 남아 "안 바꿈"이 되고, 명시적으로 보낸 `null` 만 `None` 으로 들어간다. 전화번호에서
    # 그 둘은 "안 바꿈"과 "지움"으로 갈린다.
    return SuccessResponse(
        data=usecase.execute(member_id=member_id, admin=admin, **req.model_dump(exclude_unset=True))
    )


@dashboard_router.delete(
    "/users/{member_id}",
    response_model=SuccessResponse[MemberDetailResult],
    # 자기 자신 정지 = 즉시 자기잠금. 인가 규칙이라 도메인이 아니라 여기서 막는다.
    dependencies=[Depends(forbid_self_target)],
)
def suspend_dashboard_user(
    member_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: SuspendMemberUsecase = Depends(get_suspend_dashboard_member_usecase),
):
    # 세션은 인증을 걸기 위해 선언만 한다 — 자기잠금은 위 `forbid_self_target` 이 막고,
    # 유스케이스는 누가 눌렀는지를 쓰지 않는다(감사 컬럼이 없다).
    return SuccessResponse(data=usecase.execute(member_id=member_id))


@dashboard_router.get(
    "/users/{member_id}/memberships",
    response_model=SuccessResponse[list[MembershipResult]],
)
def list_dashboard_memberships(
    member_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListMembershipsUsecase = Depends(get_list_dashboard_memberships_usecase),
):
    return SuccessResponse(data=usecase.execute(member_id=member_id))


@dashboard_router.post(
    "/users/{member_id}/memberships",
    response_model=SuccessResponse[MembershipResult],
)
def create_dashboard_membership(
    member_id: UUID,
    req: CreateDashboardMembershipRequest,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: CreateMembershipUsecase = Depends(get_create_dashboard_membership_usecase),
):
    return SuccessResponse(
        data=usecase.execute(
            member_id=member_id,
            store_id=req.store_id,
            store_role=req.store_role,
        )
    )


@dashboard_router.patch(
    "/users/{member_id}/memberships/{membership_id}",
    response_model=SuccessResponse[MembershipResult],
)
def update_dashboard_membership(
    member_id: UUID,
    membership_id: UUID,
    req: UpdateDashboardMembershipRequest,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: UpdateMembershipUsecase = Depends(get_update_dashboard_membership_usecase),
):
    # `exclude_unset` 이라 **안 보낸 키는 아예 없다** — 유스케이스 기본값(`NOT_SENT`)이 그대로
    # 남아 "안 바꿈"이 된다. 회원 수정 라우터와 같은 모양이다.
    return SuccessResponse(
        data=usecase.execute(
            member_id=member_id,
            membership_id=membership_id,
            **req.model_dump(exclude_unset=True),
        )
    )


@dashboard_router.delete(
    "/users/{member_id}/memberships/{membership_id}",
    response_model=SuccessResponse[MembershipResult],
)
def archive_dashboard_membership(
    member_id: UUID,
    membership_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ArchiveMembershipUsecase = Depends(get_archive_dashboard_membership_usecase),
):
    return SuccessResponse(data=usecase.execute(member_id=member_id, membership_id=membership_id))


@dashboard_router.put(
    "/stores/{store_id}/owner",
    response_model=SuccessResponse[OwnerTransferResult],
)
def transfer_store_owner(
    store_id: UUID,
    req: TransferStoreOwnerRequest,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: TransferStoreOwnerUsecase = Depends(get_transfer_store_owner_usecase),
):
    return SuccessResponse(data=usecase.execute(store_id=store_id, member_id=req.member_id))


@dashboard_router.post(
    "/stores",
    status_code=201,
    response_model=SuccessResponse[StoreCreatedResult],
    response_model_exclude_none=True,
)
def create_store(
    req: CreateStoreRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: CreateStoreUsecase = Depends(get_create_store_usecase),
):
    # 매장 생성과 소유자 초대 발급이 **한 유즈케이스·한 트랜잭션**이다(08 문서 7판) —
    # 실패해도 매장 행만 남는 부분 커밋이 생기지 않는다.
    return SuccessResponse(
        data=usecase.execute(
            name=req.name,
            store_type=req.store_type,
            address=req.address,
            issue_owner_invitation=req.issue_owner_invitation,
            created_by_member_id=admin.member_id,
        )
    )


@dashboard_router.get("/stores", response_model=SuccessResponse[StoreListResult])
def list_stores(
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListStoresUsecase = Depends(get_dashboard_list_stores_usecase),
):
    return SuccessResponse(data=usecase.execute())


@dashboard_router.get("/stores/{store_id}", response_model=SuccessResponse[StoreDetailResult])
def get_store_detail(
    # `UUID` 로 받고 아래에서 `str()` 로 접는다 — 조회 포트
    # (`StoreQueries.get_store_detail(store_id: str)`)는 `str` 계약을 유지한다.
    # `UUID` 로 선언해야 비-`UUID` 입력이 FastAPI 검증에서 422 로 걸린다 — 핸들러
    # 안에서 직접 `UUID(store_id)` 를 부르면 `ValueError` 가 새어나가 500 이 된다.
    store_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetStoreDetailUsecase = Depends(get_dashboard_store_detail_usecase),
):
    # 유즈케이스가 낸 Result 를 옮겨 담지 않고 그대로 통과시킨다 — 어댑터에 따로 응답
    # 타입을 두면 같은 모양이 두 벌이 되고 여기가 필드를 베끼는 일만 하게 된다.
    return SuccessResponse(data=usecase.execute(store_id=str(store_id)))


@dashboard_router.get(
    "/stores/{store_id}/readings", response_model=SuccessResponse[SensorReadingLogsPageResult]
)
def get_sensor_reading_logs(
    store_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    cursor: Optional[str] = None,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetSensorReadingLogsUsecase = Depends(get_dashboard_sensor_reading_logs_usecase),
):
    return SuccessResponse(data=usecase.execute(store_id=store_id, limit=limit, cursor=cursor))


@dashboard_router.get("/stores/{store_id}/commands", response_model=SuccessResponse[CommandLogsPageResult])
def get_commands_logs(
    store_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: Optional[str] = None,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetCommandsLogsUsecase = Depends(get_dashboard_commands_logs_usecase),
):
    return SuccessResponse(data=usecase.execute(store_id=store_id, limit=limit, cursor=cursor))


@dashboard_router.post("/stores/{store_id}/commands", response_model=SuccessResponse[ManualControlResponse])
async def manual_control(
    store_id: str,
    request: ManualControlRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ManualControlUsecase = Depends(get_manual_control_usecase),
):
    result = await usecase.execute(
        store_id=store_id,
        aircon_id=request.aircon_id,
        admin=admin,
        power=request.power,
        target_temp_c=request.target_temp_c,
        mode=request.mode,
        fan=request.fan,
        swing=request.swing,
    )
    return SuccessResponse(
        data=ManualControlResponse(
            control_request_id=result.control_request_id,
            command_id=result.command_id,
            status=result.status,
        )
    )


# --- 에어컨 CRUD ---


@dashboard_router.get("/stores/{store_id}/aircons")
def list_aircons(
    store_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListAirconsWithNodesUsecase = Depends(get_list_aircons_with_nodes_usecase),
):
    return success(usecase.execute(store_id))


@dashboard_router.post("/stores/{store_id}/aircons")
def create_aircon(
    store_id: UUID,
    req: CreateAirconRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: CreateAirconUsecase = Depends(get_create_aircon_usecase),
):
    result = usecase.execute(
        admin=admin,
        store_id=store_id,
        name=req.name,
        brand=req.brand,
        protocol=req.protocol,
        rated_kw=req.rated_kw,
        model=req.model,
        install_location=req.install_location,
    )
    return success(result)


@dashboard_router.post(
    "/stores/{store_id}/invitations",
    response_model=SuccessResponse[StoreInvitationIssuedResult],
)
def issue_store_invitation(
    store_id: UUID,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: CreateStoreInvitationUsecase = Depends(get_create_store_invitation_usecase),
):
    return SuccessResponse(data=usecase.execute(store_id=store_id, created_by_member_id=admin.member_id))


@dashboard_router.delete(
    "/stores/{store_id}/invitations",
    response_model=SuccessResponse[StoreInvitationRevokedResult],
)
def revoke_store_invitation(
    store_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: RevokeStoreInvitationUsecase = Depends(get_revoke_store_invitation_usecase),
):
    return SuccessResponse(data=usecase.execute(store_id=store_id))


@dashboard_router.get("/stores/{store_id}/aircons/{aircon_id}")
def get_aircon_detail(
    store_id: UUID,
    aircon_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetAirconDetailUsecase = Depends(get_aircon_detail_usecase),
):
    result = usecase.execute(store_id, aircon_id)
    if result is None:
        from app.common.error import AppException, DeviceErrorCode

        raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
    return success(result)


@dashboard_router.delete("/stores/{store_id}/aircons/{aircon_id}")
def delete_aircon(
    store_id: UUID,
    aircon_id: UUID,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: DeleteAirconUsecase = Depends(get_delete_aircon_usecase),
):
    count = usecase.execute(admin, store_id, aircon_id)
    return success({"unpaired_nodes": count})


@dashboard_router.patch("/stores/{store_id}/aircons/{aircon_id}")
def update_aircon(
    store_id: UUID,
    aircon_id: UUID,
    req: UpdateAirconRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: UpdateAirconUsecase = Depends(get_update_aircon_usecase),
):
    # `exclude_unset` 이라 **안 보낸 키는 아예 없다** — 유스케이스 기본값(`NOT_SENT`)이
    # 그대로 남아 "안 보냄" 이 된다. dict 를 만들어 넘기면 그 구분이 시그니처에서 사라진다.
    result = usecase.execute(
        admin=admin,
        store_id=store_id,
        aircon_id=aircon_id,
        **req.model_dump(exclude_unset=True),
    )
    return success(result)


# --- 노드 페어링 ---


@dashboard_router.patch("/stores/{store_id}/aircons/{aircon_id}/nodes")
def pair_nodes(
    store_id: UUID,
    aircon_id: UUID,
    req: PairNodesRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: PairNodesWithAirconUsecase = Depends(get_pair_nodes_with_aircon_usecase),
):
    # DTO 를 dict 로 되풀지 않는다 — 타입만 사라지고 결합은 그대로다(Usecase §2).
    usecase.execute(
        admin=admin,
        aircon_id=aircon_id,
        pairings=[NodePairing(node_type=n.node_type, node_id=n.node_id) for n in req.nodes],
    )
    return success()


@dashboard_router.delete("/stores/{store_id}/aircons/{aircon_id}/nodes/{node_id}")
def unpair_node(
    store_id: UUID,
    aircon_id: UUID,
    node_id: UUID,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: UnpairNodeFromAirconUsecase = Depends(get_unpair_node_from_aircon_usecase),
):
    usecase.execute(admin=admin, node_id=node_id, aircon_id=aircon_id)
    return success()


# --- 존 관리 ---
#
# 앞 다섯은 `/stores/{store_id}/aircons` 와 동형이다. 뒤 둘이 닮은 것은 노드 페어링 둘 중
# `unpair_node` 쪽뿐이다 — 뒤 둘도 그것처럼 **한 대씩** 다루고 본문 없이 경로 인자만 받는다.
# 반대편 `pair_nodes` 는 본문(`PairNodesRequest.nodes`)으로 목록을 한 번에 받아 모양이 다르다.
#
# 에어컨 갈래와 갈리는 자리 둘: **부재 판정을 라우터가 지지 않는다** — 존 유즈케이스는 없는
# 존을 스스로 404 로 접는다(근거는 `application/zone/get_zone_detail_usecase.py` 모듈
# docstring). 그리고 삭제 응답이 빈 봉투다 — `delete_aircon` 은 `{"unpaired_nodes": n}` 을
# 싣는데 존 D 슬롯은 그 수를 안 돌려준다(`ZoneRepository.delete` docstring).


@dashboard_router.get("/stores/{store_id}/zones")
def list_zones(
    store_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListZonesUsecase = Depends(get_list_zones_usecase),
):
    return success(usecase.execute(store_id))


@dashboard_router.post("/stores/{store_id}/zones")
def create_zone(
    store_id: UUID,
    req: CreateZoneRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: CreateZoneUsecase = Depends(get_create_zone_usecase),
):
    return success(usecase.execute(admin=admin, store_id=store_id, name=req.name))


@dashboard_router.get("/stores/{store_id}/zones/{zone_id}")
def get_zone_detail(
    store_id: UUID,
    zone_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetZoneDetailUsecase = Depends(get_zone_detail_usecase),
):
    return success(usecase.execute(store_id, zone_id))


@dashboard_router.patch("/stores/{store_id}/zones/{zone_id}")
def update_zone(
    store_id: UUID,
    zone_id: UUID,
    req: UpdateZoneRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: UpdateZoneUsecase = Depends(get_update_zone_usecase),
):
    # `exclude_unset` 이라 **안 보낸 키는 아예 없다** — 유스케이스 기본값(`NOT_SENT`)이
    # 그대로 남아 "안 보냄" 이 된다.
    return success(
        usecase.execute(
            admin=admin,
            store_id=store_id,
            zone_id=zone_id,
            **req.model_dump(exclude_unset=True),
        )
    )


@dashboard_router.delete("/stores/{store_id}/zones/{zone_id}")
def delete_zone(
    store_id: UUID,
    zone_id: UUID,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: DeleteZoneUsecase = Depends(get_delete_zone_usecase),
):
    usecase.execute(admin=admin, store_id=store_id, zone_id=zone_id)
    return success()


# 배정은 **한 대씩** 다룬다 — 존↔에어컨이 1:N 이라 붙이고 떼는 것이 각각 UPDATE 한
# 문장이다. 그래서 본문이 없고 경로 인자만 있다(요청 DTO 자체가 없다).
@dashboard_router.put("/stores/{store_id}/zones/{zone_id}/aircons/{aircon_id}")
def assign_zone_aircon(
    store_id: UUID,
    zone_id: UUID,
    aircon_id: UUID,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: AssignAirconToZoneUsecase = Depends(get_assign_aircon_to_zone_usecase),
):
    usecase.execute(admin=admin, store_id=store_id, zone_id=zone_id, aircon_id=aircon_id)
    return success()


@dashboard_router.delete("/stores/{store_id}/zones/{zone_id}/aircons/{aircon_id}")
def detach_zone_aircon(
    store_id: UUID,
    zone_id: UUID,
    aircon_id: UUID,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: DetachAirconFromZoneUsecase = Depends(get_detach_aircon_from_zone_usecase),
):
    usecase.execute(admin=admin, store_id=store_id, zone_id=zone_id, aircon_id=aircon_id)
    return success()


# 시간표는 **존 자원 아래 한 자리**다(`…/zones/{zone_id}/schedule`). 전용 라우터 파일을
# 만들지 않는다 — 이 레포는 라우터를 client-surface(dashboard/mobile/device) 단위로만
# 가른다. 저장이 `PATCH` 인 것은 본문이 **편집 목록**이라서다(D6 정정): 보낸 편집만 저장되고 안
# 보낸 좌표는 그대로 남는다. 같은 시간표를 여기서는 운영자가, 모바일에서는 사장님이 같은
# `SaveZoneScheduleUsecase` 로 고치고, 이력의 까닭(`OPERATOR`·`OWNER`)으로 갈린다.


@dashboard_router.get("/stores/{store_id}/zones/{zone_id}/schedule")
def get_zone_schedule(
    store_id: UUID,
    zone_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetZoneScheduleUsecase = Depends(get_zone_schedule_usecase),
):
    return success(usecase.execute(store_id=store_id, zone_id=zone_id))


@dashboard_router.patch("/stores/{store_id}/zones/{zone_id}/schedule")
def save_zone_schedule(
    store_id: UUID,
    zone_id: UUID,
    req: SaveZoneScheduleRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: SaveZoneScheduleUsecase = Depends(get_save_zone_schedule_usecase),
):
    # DTO 를 dict 로 되풀지 않는다 — 타입만 사라지고 결합은 그대로다(Usecase §2).
    # 좌표의 존 축은 경로가 정하므로 `zone_id` 는 넘기는 입력에 없다.
    # 모양 규칙 거절을 응답으로 옮기는 일은 `build_zone_schedule_ops` 가 진다.
    ops = build_zone_schedule_ops(req.ops)

    return success(
        usecase.execute(
            actor_member_id=UUID(admin.member_id),
            cause=ScheduleChangeCause.OPERATOR,
            store_id=store_id,
            zone_id=zone_id,
            ops=ops,
        )
    )


# 추적 창구는 **존 아래가 아니라 매장 아래**다(`…/stores/{store_id}/schedule-changes`).
# 존이 지워진 이력도 목록에 떠야 하는데(귀속이 풀려 `zone_id` 가 비어 있다) 존 아래 두면
# 그 행들이 경로로 닿을 수 없는 자리가 된다 — 이력을 남긴 이유가 *"지워진 뒤에도 무엇이
# 있었는지 안다"* 이므로 그러면 표가 자기 목적을 잃는다.
#
# **쿼리 파라미터를 요청 DTO 로 묶지 않는다** — 이 레포의 커서 목록 창구들
# (`…/readings` · `…/commands` · `…/work-orders`)이 전부 `Query()` 를 그대로 든다.
# 여기서만 DTO 를 두면 같은 모양의 창구가 두 철자로 갈린다.


@dashboard_router.get(
    "/stores/{store_id}/schedule-changes",
    response_model=SuccessResponse[ZoneScheduleChangesPageResult],
)
def list_zone_schedule_changes(
    store_id: UUID,
    # 페이지 크기 방어: 형제 목록 창구와 같은 상한이다.
    limit: int = Query(default=50, ge=1, le=200),
    cursor: Optional[str] = None,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListZoneScheduleChangesUsecase = Depends(get_list_zone_schedule_changes_usecase),
):
    return success(usecase.execute(store_id=store_id, limit=limit, cursor=cursor))


# --- 허브 관리 ---


@dashboard_router.get("/stores/{store_id}/hubs")
def list_hubs(
    store_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListHubsUsecase = Depends(get_list_hubs_usecase),
):
    return success(usecase.execute(store_id))


@dashboard_router.post("/stores/{store_id}/hubs")
def assign_hub(
    store_id: UUID,
    req: AssignHubRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: AssignHubUsecase = Depends(get_assign_hub_usecase),
):
    result = usecase.execute(admin, req.mac_address, store_id, req.name)
    return success(result)


@dashboard_router.get("/stores/{store_id}/hubs/{hub_id}")
def get_hub_detail(
    store_id: UUID,
    hub_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetHubDetailUsecase = Depends(get_hub_detail_usecase),
):
    result = usecase.execute(store_id, hub_id)
    if result is None:
        from app.common.error import AppException, DeviceErrorCode

        raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
    return success(result)


@dashboard_router.delete("/stores/{store_id}/hubs/{hub_id}")
def unassign_hub(
    store_id: UUID,
    hub_id: UUID,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: UnassignHubUsecase = Depends(get_unassign_hub_usecase),
):
    count = usecase.execute(admin, hub_id, store_id)
    return success({"unpaired_nodes": count})


# --- 허브 화이트리스트 (설계 §9) ---


@dashboard_router.post("/stores/{store_id}/hubs/{hub_id}/nodes")
async def place_node_on_hub(
    store_id: UUID,
    hub_id: UUID,
    req: PlaceNodeOnHubRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: PlaceNodeOnHubUsecase = Depends(get_place_node_on_hub_usecase),
):
    result = await usecase.execute(admin=admin, store_id=store_id, hub_id=hub_id, mac_address=req.mac_address)
    return success(result)


@dashboard_router.delete("/stores/{store_id}/hubs/{hub_id}/nodes/{node_id}")
async def unplace_node_from_hub(
    store_id: UUID,
    hub_id: UUID,
    node_id: UUID,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: UnplaceNodeFromHubUsecase = Depends(get_unplace_node_from_hub_usecase),
):
    result = await usecase.execute(admin=admin, store_id=store_id, hub_id=hub_id, node_id=node_id)
    return success(result)


@dashboard_router.post("/stores/{store_id}/hubs/{hub_id}/whitelist/sync")
async def sync_hub_whitelist(
    store_id: UUID,
    hub_id: UUID,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: SyncHubWhitelistUsecase = Depends(get_sync_hub_whitelist_usecase),
):
    result = await usecase.execute(admin=admin, store_id=store_id, hub_id=hub_id)
    return success(result)


@dashboard_router.get("/stores/{store_id}/hubs/{hub_id}/whitelist")
def get_hub_whitelist(
    store_id: UUID,
    hub_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetHubWhitelistUsecase = Depends(get_get_hub_whitelist_usecase),
):
    result = usecase.execute(store_id=store_id, hub_id=hub_id)
    return success(result)


# --- 미배정/미할당 ---


@dashboard_router.get("/stores/{store_id}/nodes/unassigned")
def list_unassigned_nodes(
    store_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListUnassignedNodesUsecase = Depends(get_list_unassigned_nodes_usecase),
):
    return success(usecase.execute(store_id))


@dashboard_router.get("/hubs/unassigned")
def list_unassigned_hubs(
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListUnassignedHubsUsecase = Depends(get_list_unassigned_hubs_usecase),
):
    return success(usecase.execute())


# --- 기기 대장(devices) ---
#
# `/api/v1/devices` 는 이미 **기기로 나가는 명령**이 점유하고 있어서 대장이 그 이름을 못
# 쓴다(설계문서 API 절). `/dashboard` 아래 두는 근거는 호출자가 같다는 것이다 — 관리
# 리소스 대부분이 이미 여기 살고, 재고는 관리자 전용이라 모바일이 부를 일이 없다.


@dashboard_router.post("/devices", response_model=SuccessResponse[DeviceResult])
def register_device(
    req: RegisterDeviceRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: RegisterDeviceUsecase = Depends(get_register_device_usecase),
):
    """물건 한 대를 기기 대장에 올린다 — MAC·종류와 메모를 받아 대장 한 줄을 돌려준다.

    등록은 배치를 만들지 않는다. 응답의 `store_id`·`store_name` 은 언제나 비어 있고, 그
    물건이 매장에 서는 것은 실제로 켜져서 `announce` 를 보낼 때다.

    실패: MAC 형식이나 종류 어휘가 틀리면 422, 같은 MAC 이 이미 대장에 있으면 409.
    """
    # DTO 를 통째로 넘기지 않는다 — 넘기면 유즈케이스가 채널의 입력 모양에 묶인다.
    result = usecase.execute(
        admin=admin,
        mac_address=req.mac_address,
        device_type=req.device_type,
        serial_no=req.serial_no,
        model=req.model,
        firmware_version=req.firmware_version,
        note=req.note,
    )
    return success(result)


@dashboard_router.get("/devices", response_model=SuccessResponse[DeviceListResult])
def list_devices(
    # 어휘를 그대로 받는다 — usecase 가 `DeviceType` 을 받는다고 선언하므로, 여기서
    # 문자열로 받으면 그 타입이 거짓이 된다. 허용 값은 셋 그대로다.
    device_type: Optional[DeviceType] = Query(default=None),
    deployed: Optional[bool] = Query(default=None),
    # 기본은 보유 중만이다 — 폐기한 물건이 재고 화면을 채우면 "지금 몇 대 있나" 가 흐려진다.
    retired: bool = Query(default=False),
    limit: int = Query(default=50, ge=1, le=200),
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListDevicesUsecase = Depends(get_list_devices_usecase),
):
    """기기 대장 재고 목록 — 종류·배치 여부·폐기로 걸러 한 페이지와 전체 건수를 돌려준다.

    걸리는 물건이 없으면 빈 목록과 0 이다. 실패: 필터 값이나 `limit` 이 허용 범위를
    벗어나면 422.
    """
    return success(
        usecase.execute(
            device_type=device_type,
            deployed=deployed,
            retired=retired,
            limit=limit,
        )
    )


@dashboard_router.patch("/devices/{mac}", response_model=SuccessResponse[DeviceUpdatedResult])
def update_device(
    mac: MacPath,
    req: UpdateDeviceRequest,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: UpdateDeviceUsecase = Depends(get_update_device_usecase),
):
    """대장 한 줄의 메모를 고치거나, **단독 전송으로** 용도를 전환한다.

    보낸 키만 바뀐다 — 안 보낸 것은 안 건드리고, `null` 을 보낸 것은 비운다.
    `device_type` 을 보내면 그것은 용도 전환이라 배치 줄(`nodes`)까지 함께 움직이고,
    에어컨 페어링이 끊긴다 — 끊긴 상대는 응답의 `unpaired_from` 에 실린다.

    실패: 본문이 비거나 전환을 다른 항목과 섞어 보내거나 허브가 얽힌 전환이면 400,
    없는 MAC 이면 404, 다른 기기가 쓰는 일련번호면 409, 스키마 밖 필드
    (`mac_address`·`retired_at` 포함)를 실으면 422.
    """
    # 보낸 키만 넘긴다 — `exclude_unset=True` 가 "안 보냄"과 "null 을 보냄"을 가르는 유일한
    # 자리다. 통째로 넘기면 안 보낸 칸의 기본 `None` 이 "비워라"로 읽혀 메모가 지워진다.
    return success(usecase.execute(admin=admin, mac_address=mac, **req.model_dump(exclude_unset=True)))


@dashboard_router.delete("/devices/{mac}", response_model=SuccessResponse[None])
def delete_device(
    mac: MacPath,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: DeleteDeviceUsecase = Depends(get_delete_device_usecase),
):
    """대장 한 줄을 지운다 — 잘못 올린 물건의 회수 경로다.

    폐기(`POST /{mac}/retire`)와 다르다. 폐기는 이력이 남고 되돌릴 수 있지만 삭제는
    *"애초에 잘못 적었다"* 라 남을 것이 없다. MAC 은 PK 라 못 고치므로 오타 등록을
    바로잡는 길이 이것뿐이다.

    실패: 없는 MAC 이면 404, 배치 줄이 있으면 409(어느 매장·허브인지가 메시지에 실린다).
    """
    usecase.execute(admin=admin, mac_address=mac)
    # 지운 물건의 값을 안 싣는다 — 그 모양이 "아직 있다"로 읽힌다.
    return success()


@dashboard_router.post("/devices/{mac}/retire", response_model=SuccessResponse[DeviceResult])
def retire_device(
    mac: MacPath,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: RetireDeviceUsecase = Depends(get_retire_device_usecase),
):
    """물건을 폐기로 표시한다. 이미 폐기된 것을 다시 보내도 200 이다(멱등).

    실패: 배치 줄이 있으면 409. **배치 줄을 지우는 창구는 아직 없다** — 매장에서 떼는
    것(`DELETE /stores/{store_id}/hubs/{hub_id}`)은 `store_id` 만 비우고 줄은 남기므로 그것으로
    이 409 가 풀리지 않는다. 지금 폐기가 닿는 것은 한 번도 안 꽂아 본 창고 물건이다. 배치까지 함께 지우면
    되살림이 반쪽이 되어 "어느 매장 어느 허브였나"가 사라진다(설계 결정 Q3).
    없는 MAC 이면 404.
    """
    return success(usecase.execute(admin=admin, mac_address=mac))


@dashboard_router.delete("/devices/{mac}/retire", response_model=SuccessResponse[DeviceResult])
def restore_device(
    mac: MacPath,
    admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: RestoreDeviceUsecase = Depends(get_restore_device_usecase),
):
    """폐기 표시를 지운다 — 오폭의 되돌림. 폐기 아닌 것에 보내도 200 이다(멱등).

    **배치는 안 건드린다** — 폐기가 배치를 안 건드렸으므로 대칭이다.

    실패: 없는 MAC 이면 404.
    """
    return success(usecase.execute(admin=admin, mac_address=mac))


# --- 설치 작업(work order) ---


@dashboard_router.post(
    "/stores/{store_id}/work-orders",
    response_model=SuccessResponse[WorkOrderDetailResult],
)
def create_work_order(
    store_id: UUID,
    req: CreateWorkOrderRequest,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: CreateWorkOrderUsecase = Depends(get_create_work_order_usecase),
):
    """매장에 설치 작업서를 만든다 — 설치자·예정일과 이 설치에 묶을 허브/노드를 받아 작업서 상세를 돌려준다.

    실패: 매장·허브·노드를 못 찾으면 404, 장치 목록이 비었거나 다른 매장 장치가 섞이면 422,
    설치자 이름·전화번호·메모가 형식에 맞지 않으면 422.
    """
    result = usecase.execute(
        store_id=store_id,
        installer_name=req.installer_name,
        installer_phone=req.installer_phone,
        scheduled_date=req.scheduled_date,
        note=req.note,
        hub_ids=req.hub_ids,
        node_ids=req.node_ids,
    )
    return success(result)


@dashboard_router.get(
    "/work-orders",
    response_model=SuccessResponse[list[WorkOrderSummaryResult]],
)
def list_work_orders(
    # 어휘를 그대로 받는다 — usecase 가 `WorkOrderStatus` 를 받는다고 선언하므로,
    # 여기서 문자열로 받으면 그 타입이 거짓이 된다. 허용 값은 셋 그대로다.
    status: Optional[WorkOrderStatus] = Query(default=None),
    store_id: Optional[UUID] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: ListWorkOrdersUsecase = Depends(get_list_work_orders_usecase),
):
    """설치 작업서 목록 — 상태·매장으로 걸러 요약(매장명·장치 개수 포함)을 돌려준다.

    걸리는 작업서가 없으면 빈 목록이다. 실패: 필터 값이나 `limit` 이 허용 범위를 벗어나면 422.
    """
    return success(usecase.execute(status=status, store_id=store_id, limit=limit))


@dashboard_router.get(
    "/work-orders/{work_order_id}",
    response_model=SuccessResponse[WorkOrderDetailResult],
)
def get_work_order_detail(
    work_order_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetWorkOrderDetailUsecase = Depends(get_work_order_detail_usecase),
):
    """설치 작업서 하나의 상세 — 배정된 허브·노드 목록을 함께 돌려준다.

    실패: 그런 작업서가 없으면 404.
    """
    return success(usecase.execute(work_order_id=work_order_id))


@dashboard_router.post(
    "/work-orders/{work_order_id}/complete",
    response_model=SuccessResponse[WorkOrderCloseResult],
)
def complete_work_order(
    work_order_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: CompleteWorkOrderUsecase = Depends(get_complete_work_order_usecase),
):
    """설치 작업서를 완료 처리한다 — 완료된 작업서 상세와 그 뒤의 매장 상태(`store_status`)를 돌려준다.

    실패: 그런 작업서가 없으면 404, 이미 완료·취소된 작업서면 409.
    """
    return success(usecase.execute(work_order_id=work_order_id))


@dashboard_router.post(
    "/work-orders/{work_order_id}/cancel",
    response_model=SuccessResponse[WorkOrderCloseResult],
    # 위 완료와 달리 `store_status` 가 이 경로에서는 **항상** 빈다. 그래도
    # `response_model_exclude_none=True`(위 `create_store` 가 쓰는 것)를 붙이지 않는다 —
    # 오늘 wire 는 `"store_status": null` 을 싣고(`tests/wire/__snapshots__/
    # dashboard_cancel_work_order.json`), 이 핸들러는 `success()` 로 Response 를 직접
    # 돌려줘 필드 필터가 아예 돌지 않는다. 붙이면 명세만 "그 키가 없다"로 바뀌어
    # wire 와 어긋난다.
)
def cancel_work_order(
    work_order_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: CancelWorkOrderUsecase = Depends(get_cancel_work_order_usecase),
):
    """설치 작업서를 취소한다 — 취소된 작업서 상세를 돌려준다. 매장 상태는 바꾸지 않으므로 `store_status` 는 null 이다.

    실패: 그런 작업서가 없으면 404, 이미 완료·취소된 작업서면 409.
    """
    return success(usecase.execute(work_order_id=work_order_id))


# ── 스케줄 / 오버라이드 엔드포인트 ──────────────────────────────────────────


@dashboard_router.get(
    "/stores/{store_id}/schedule",
    response_model=SuccessResponse[StoreScheduleResult],
)
def get_store_schedule(
    # 바로 아래 PUT 과 같은 이유로 `UUID` 다 — 조회 포트가 `str` 계약이라
    # 경계에서 `str()` 로 접는다. `UUID` 로 선언해야 비-`UUID` 입력이 422 로 걸린다.
    store_id: UUID,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetStoreScheduleUsecase = Depends(get_get_store_schedule_usecase),
):
    return success(usecase.execute(store_id=str(store_id)))


@dashboard_router.put(
    "/stores/{store_id}/schedule",
    response_model=SuccessResponse[StoreScheduleResult],
)
def save_store_schedule(
    # `str` 이 아니라 `UUID` 다 — 정본 U 슬롯이 `UUID` 를 받으므로 변환이 어딘가에서
    # 일어나야 하는데, 핸들러 안에서 `UUID(store_id)` 를 부르면 비-UUID 입력이
    # ValueError 로 새어나가 500 이 된다(`tests/unit/test_dashboard_router_path_validation.py`
    # 의 모듈 docstring 이 그 패턴을 금지한다). 여기 선언하면 FastAPI 가 422 로 거른다.
    #
    # **이 라우트는 처리됐다.** 이 파일에 `store_id: str` 로 남은 자리는 아직 여럿이고,
    # 개수는 여기 적지 않는다(적는 순간 낡는다) — 세려면:
    #     grep -HnE '^ +store_id: str,' app/core/adapters/inbound/dashboard_router.py
    # (앞 공백 + 끝 쉼표로 앵커한다 — 안 그러면 이 주석 자신이 함께 잡힌다.
    #  `-H` 는 단일 파일 grep 이 파일명을 안 붙이는 것을 막는다 —
    #  `tests/unit/test_counting_commands_are_alive.py` 가 그 접두사로 자기참조를 잰다.)
    #
    # 여기서 이름으로 지목했던 매장 조회 둘(GET `/stores/{store_id}` ·
    # GET `/stores/{store_id}/schedule`)은 **닫혔다** — 조회 포트의 `str` 계약은
    # 그대로 두고 핸들러가 `str(store_id)` 로 접는 모양이다.
    # 나머지 `str` 자리가 500 인지 아닌지는 **각자 재라** — 여기서 전칭으로 주장하지 않는다.
    store_id: UUID,
    req: StoreScheduleRequest,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: SaveStoreScheduleUsecase = Depends(get_save_store_schedule_usecase),
):
    return success(usecase.execute(store_id=store_id, schedule=req))


@dashboard_router.get(
    "/stores/{store_id}/control",
    response_model=SuccessResponse[ControlStatusResult],
)
def get_control_status(
    store_id: str,
    _admin: DashboardSession = Security(get_dashboard_admin_session),
    usecase: GetControlStatusUsecase = Depends(get_get_control_status_usecase),
):
    return success(usecase.execute(store_id))
