from typing import Literal, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Security

from app.common.dependencies import (
    get_aircon_detail_usecase,
    get_cancel_work_order_usecase,
    get_complete_work_order_usecase,
    get_create_aircon_usecase,
    get_create_store_invitation_usecase,
    get_create_store_usecase,
    get_create_work_order_usecase,
    get_dashboard_admin_session,
    get_dashboard_commands_logs_usecase,
    get_dashboard_list_stores_usecase,
    get_dashboard_manual_control_usecase,
    get_dashboard_savings_estimate_usecase,
    get_dashboard_sensor_reading_logs_usecase,
    get_dashboard_store_detail_usecase,
    get_delete_aircon_usecase,
    get_get_control_status_usecase,
    get_get_store_schedule_usecase,
    get_hub_detail_usecase,
    get_list_aircons_with_nodes_usecase,
    get_list_hubs_usecase,
    get_list_unassigned_nodes_usecase,
    get_list_unregistered_hubs_usecase,
    get_list_work_orders_usecase,
    get_manage_override_usecase,
    get_pair_nodes_with_aircon_usecase,
    get_register_hub_usecase,
    get_revoke_store_invitation_usecase,
    get_save_store_schedule_usecase,
    get_unpair_node_from_aircon_usecase,
    get_unregister_hub_usecase,
    get_update_aircon_usecase,
    get_work_order_detail_usecase,
)
from app.common.response import success
from app.core.adapters.inbound.dto.dashboard_request import (
    CreateAirconRequest,
    CreateOverrideRequest,
    CreateStoreRequest,
    CreateWorkOrderRequest,
    ManualControlRequest,
    PairNodesRequest,
    RegisterHubRequest,
    StoreScheduleRequest,
    UpdateAirconRequest,
)
from app.core.adapters.inbound.dto.dashboard_response import (
    AirconResponse,
    CommandLogResponse,
    CommandLogsResponse,
    ControlOverrideResponse,
    ControlStatusResponse,
    DashboardAirconResponse,
    DashboardDeviceSummaryResponse,
    DashboardHubResponse,
    DashboardMetricResponse,
    DashboardNodeResponse,
    DashboardPolicySummaryResponse,
    DashboardStoreDetailResponse,
    DashboardStoreListsResponse,
    DashboardStoreOwnerResponse,
    DashboardStoreSummaryResponse,
    ManualControlResponse,
    OperatingHourGroupResponse,
    OperatingScheduleResponse,
    PeakPeriodResponse,
    SavingsEstimateResponse,
    SensorReadingLogResponse,
    SensorReadingLogsResponse,
    SpecialDayResponse,
    StoreCreatedResponse,
    StoreInvitationResponse,
    StoreInvitationRevokedResponse,
    StoreScheduleResponse,
    SuccessResponse,
    TemperatureScheduleResponse,
    ZoneSummaryResponse,
)
from app.core.application import (
    GetCommandsLogsUsecase,
    GetControlStatusUsecase,
    GetSavingsEstimateUsecase,
    GetSensorReadingLogsUsecase,
    GetStoreDetailUsecase,
    GetStoreScheduleUsecase,
    ListStoresUsecase,
    ManageOverrideUsecase,
    ManualControlUsecase,
    SaveStoreScheduleUsecase,
)
from app.core.application.dashboard import (
    CancelWorkOrderUsecase,
    CompleteWorkOrderUsecase,
    CreateAirconUsecase,
    CreateStoreInvitationUsecase,
    CreateStoreUsecase,
    CreateWorkOrderUsecase,
    GetWorkOrderDetailUsecase,
    ListWorkOrdersUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetHubDetailUsecase,
    ListAirconsWithNodesUsecase,
    ListHubsUsecase,
    ListUnassignedNodesUsecase,
    ListUnregisteredHubsUsecase,
    PairNodesWithAirconUsecase,
    RegisterHubUsecase,
    RevokeStoreInvitationUsecase,
    UnpairNodeFromAirconUsecase,
    UnregisterHubUsecase,
    UpdateAirconUsecase,
)
from app.core.domain.models.schedule import StoreSchedule
from app.core.ports.dashboard_auth import DashboardAdminSession

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@dashboard_router.post(
    "/stores",
    status_code=201,
    response_model=SuccessResponse[StoreCreatedResponse],
    response_model_exclude_none=True,
)
def create_store(
    req: CreateStoreRequest,
    admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: CreateStoreUsecase = Depends(get_create_store_usecase),
    invitation_usecase: CreateStoreInvitationUsecase = Depends(get_create_store_invitation_usecase),
):
    result = usecase.execute(req)
    if not req.issue_owner_invitation:
        return SuccessResponse(data=result)

    invitation = invitation_usecase.execute(UUID(result.id), admin.member_id)
    return SuccessResponse(
        data=StoreCreatedResponse(
            id=result.id,
            name=result.name,
            owner_invitation=StoreInvitationResponse(
                store_id=invitation.store_id,
                connection_key=invitation.connection_key,
                invite_role=invitation.invite_role,
                expires_at=invitation.expires_at,
            ),
        )
    )


@dashboard_router.get("/stores", response_model=SuccessResponse[DashboardStoreListsResponse])
def list_stores(
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: ListStoresUsecase = Depends(get_dashboard_list_stores_usecase),
):
    stores = usecase.execute()
    return SuccessResponse(
        data=DashboardStoreListsResponse(
            items=[
                DashboardStoreSummaryResponse(
                    id=store.id,
                    name=store.name,
                    region=store.region,
                    status=store.status,
                    latest_metric=(
                        DashboardMetricResponse(
                            temperature_c=store.latest_metric.temperature_c,
                            humidity_percent=store.latest_metric.humidity_percent,
                            measured_at=store.latest_metric.measured_at,
                        )
                        if store.latest_metric is not None
                        else None
                    ),
                    devices=DashboardDeviceSummaryResponse(
                        online_hub_count=store.devices.online_hub_count,
                        total_hub_count=store.devices.total_hub_count,
                        online_node_count=store.devices.online_node_count,
                        total_node_count=store.devices.total_node_count,
                    ),
                    today_command_count=store.today_command_count,
                    alert_count=store.alert_count,
                )
                for store in stores
            ]
        )
    )


@dashboard_router.get("/stores/{store_id}", response_model=SuccessResponse[DashboardStoreDetailResponse])
def get_store_detail(
    store_id: str,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: GetStoreDetailUsecase = Depends(get_dashboard_store_detail_usecase),
):
    detail = usecase.execute(store_id)
    return SuccessResponse(
        data=DashboardStoreDetailResponse(
            id=detail.id,
            name=detail.name,
            address=detail.address,
            region=detail.region,
            store_type=detail.store_type,
            status=detail.status,
            owner=(
                DashboardStoreOwnerResponse(
                    member_id=detail.owner.member_id,
                    name=detail.owner.name,
                    email=detail.owner.email,
                    phone=detail.owner.phone,
                )
                if detail.owner is not None
                else None
            ),
            latest_metric=(
                DashboardMetricResponse(
                    temperature_c=detail.latest_metric.temperature_c,
                    humidity_percent=detail.latest_metric.humidity_percent,
                    measured_at=detail.latest_metric.measured_at,
                )
                if detail.latest_metric is not None
                else None
            ),
            aircons=[
                DashboardAirconResponse(
                    id=aircon.id,
                    name=aircon.name,
                    brand=aircon.brand,
                    protocol=aircon.protocol,
                    status=aircon.status,
                    model=aircon.model,
                    install_location=aircon.install_location,
                )
                for aircon in detail.aircons
            ],
            hubs=[
                DashboardHubResponse(
                    id=hub.id,
                    name=hub.name,
                    status=hub.status,
                    firmware_version=hub.firmware_version,
                    last_seen_at=hub.last_seen_at,
                )
                for hub in detail.hubs
            ],
            nodes=[
                DashboardNodeResponse(
                    id=node.id,
                    aircon_id=node.aircon_id,
                    hub_id=node.hub_id,
                    name=node.name,
                    node_type=node.node_type,
                    status=node.status,
                    firmware_version=node.firmware_version,
                    last_seen_at=node.last_seen_at,
                )
                for node in detail.nodes
            ],
            control_policy=(
                DashboardPolicySummaryResponse(
                    id=detail.control_policy.id,
                    mode=detail.control_policy.mode,
                    status=detail.control_policy.status,
                    min_target_temp=detail.control_policy.min_target_temp,
                    max_target_temp=detail.control_policy.max_target_temp,
                    default_target_temp=detail.control_policy.default_target_temp,
                )
                if detail.control_policy is not None
                else None
            ),
        )
    )


@dashboard_router.get("/stores/{store_id}/readings", response_model=SuccessResponse[SensorReadingLogsResponse])
def get_sensor_reading_logs(
    store_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    cursor: Optional[str] = None,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: GetSensorReadingLogsUsecase = Depends(get_dashboard_sensor_reading_logs_usecase),
):
    logs = usecase.execute(store_id, limit, cursor)
    return SuccessResponse(
        data=SensorReadingLogsResponse(
            items=[
                SensorReadingLogResponse(
                    id=log.id,
                    node_id=log.node_id,
                    temperature_c=log.temperature_c,
                    humidity_percent=log.humidity_percent,
                    measured_at=log.measured_at,
                    extra=log.extra,
                )
                for log in logs
            ],
            next_cursor=None,
        )
    )


@dashboard_router.get("/stores/{store_id}/commands", response_model=SuccessResponse[CommandLogsResponse])
def get_commands_logs(
    store_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: Optional[str] = None,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: GetCommandsLogsUsecase = Depends(get_dashboard_commands_logs_usecase),
):
    logs = usecase.execute(store_id, limit, cursor)
    return SuccessResponse(
        data=CommandLogsResponse(
            items=[
                CommandLogResponse(
                    id=log.id,
                    command_type=log.command_type,
                    source=log.source,
                    status=log.status,
                    aircon_id=log.aircon_id,
                    node_id=log.node_id,
                    hub_id=log.hub_id,
                    payload=log.payload,
                    sent_at=log.sent_at,
                    acked_at=log.acked_at,
                    failure_reason=log.failure_reason,
                    created_at=log.created_at,
                )
                for log in logs
            ],
            next_cursor=None,
        )
    )


@dashboard_router.post("/stores/{store_id}/commands", response_model=SuccessResponse[ManualControlResponse])
async def manual_control(
    store_id: str,
    request: ManualControlRequest,
    admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: ManualControlUsecase = Depends(get_dashboard_manual_control_usecase),
):
    result = await usecase.execute(store_id, request, admin)
    return SuccessResponse(
        data=ManualControlResponse(
            control_request_id=result.control_request_id,
            command_id=result.command_id,
            status=result.status,
        )
    )


@dashboard_router.get(
    "/stores/{store_id}/savings-estimate",
    response_model=SuccessResponse[SavingsEstimateResponse],
)
def get_savings_estimate(
    store_id: str,
    period: str = Query(default="today"),
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: GetSavingsEstimateUsecase = Depends(get_dashboard_savings_estimate_usecase),
):
    estimate = usecase.execute(store_id, period)
    return SuccessResponse(
        data=SavingsEstimateResponse(
            period=estimate.period,
            estimated_kwh=estimate.estimated_kwh,
            avoided_runtime_min=estimate.avoided_runtime_min,
            assumed_power_kw=estimate.assumed_power_kw,
            ac_count=estimate.ac_count,
            confidence=estimate.confidence,
            method=estimate.method,
            basis=estimate.basis,
            is_metered=estimate.is_metered,
        )
    )


# --- 에어컨 CRUD ---

@dashboard_router.get("/stores/{store_id}/aircons")
def list_aircons(
    store_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: ListAirconsWithNodesUsecase = Depends(get_list_aircons_with_nodes_usecase),
):
    return success(usecase.execute(store_id))


@dashboard_router.post("/stores/{store_id}/aircons")
def create_aircon(
    store_id: UUID,
    req: CreateAirconRequest,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: CreateAirconUsecase = Depends(get_create_aircon_usecase),
):
    result = usecase.execute(store_id, req.name, req.brand, req.protocol, req.rated_kw, req.model, req.install_location)
    return success(AirconResponse.model_validate(result.model_dump()))


@dashboard_router.post(
    "/stores/{store_id}/invitations",
    response_model=SuccessResponse[StoreInvitationResponse],
)
def issue_store_invitation(
    store_id: UUID,
    admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: CreateStoreInvitationUsecase = Depends(get_create_store_invitation_usecase),
):
    result = usecase.execute(store_id, admin.member_id)
    return SuccessResponse(
        data=StoreInvitationResponse(
            store_id=result.store_id,
            connection_key=result.connection_key,
            invite_role=result.invite_role,
            expires_at=result.expires_at,
        )
    )


@dashboard_router.delete(
    "/stores/{store_id}/invitations",
    response_model=SuccessResponse[StoreInvitationRevokedResponse],
)
def revoke_store_invitation(
    store_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: RevokeStoreInvitationUsecase = Depends(get_revoke_store_invitation_usecase),
):
    result = usecase.execute(store_id)
    return SuccessResponse(
        data=StoreInvitationRevokedResponse(
            store_id=result.store_id,
            invite_role=result.invite_role,
            revoked_count=result.revoked_count,
        )
    )


@dashboard_router.get("/stores/{store_id}/aircons/{aircon_id}")
def get_aircon_detail(
    store_id: UUID,
    aircon_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: GetAirconDetailUsecase = Depends(get_aircon_detail_usecase),
):
    result = usecase.execute(store_id, aircon_id)
    if result is None:
        from app.common.error import AppException, DashboardErrorCode
        raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
    return success(result)


@dashboard_router.delete("/stores/{store_id}/aircons/{aircon_id}")
def delete_aircon(
    store_id: UUID,
    aircon_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: DeleteAirconUsecase = Depends(get_delete_aircon_usecase),
):
    count = usecase.execute(store_id, aircon_id)
    return success({"unpaired_nodes": count})


@dashboard_router.patch("/stores/{store_id}/aircons/{aircon_id}")
def update_aircon(
    store_id: UUID,
    aircon_id: UUID,
    req: UpdateAirconRequest,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: UpdateAirconUsecase = Depends(get_update_aircon_usecase),
):
    fields = req.model_dump(exclude_unset=True)
    result = usecase.execute(store_id, aircon_id, fields)
    return success(AirconResponse.model_validate(result.model_dump()))


# --- 노드 페어링 ---

@dashboard_router.patch("/stores/{store_id}/aircons/{aircon_id}/nodes")
def pair_nodes(
    store_id: UUID,
    aircon_id: UUID,
    req: PairNodesRequest,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: PairNodesWithAirconUsecase = Depends(get_pair_nodes_with_aircon_usecase),
):
    nodes = [{"node_type": n.node_type, "node_id": n.node_id} for n in req.nodes]
    usecase.execute(aircon_id, nodes)
    return success()


@dashboard_router.delete("/stores/{store_id}/aircons/{aircon_id}/nodes/{node_id}")
def unpair_node(
    store_id: UUID,
    aircon_id: UUID,
    node_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: UnpairNodeFromAirconUsecase = Depends(get_unpair_node_from_aircon_usecase),
):
    usecase.execute(node_id, aircon_id)
    return success()


# --- 허브 관리 ---

@dashboard_router.get("/stores/{store_id}/hubs")
def list_hubs(
    store_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: ListHubsUsecase = Depends(get_list_hubs_usecase),
):
    return success(usecase.execute(store_id))


@dashboard_router.post("/stores/{store_id}/hubs")
def register_hub(
    store_id: UUID,
    req: RegisterHubRequest,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: RegisterHubUsecase = Depends(get_register_hub_usecase),
):
    result = usecase.execute(req.mac_address, store_id, req.name)
    return success(result)


@dashboard_router.get("/stores/{store_id}/hubs/{hub_id}")
def get_hub_detail(
    store_id: UUID,
    hub_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: GetHubDetailUsecase = Depends(get_hub_detail_usecase),
):
    result = usecase.execute(store_id, hub_id)
    if result is None:
        from app.common.error import AppException, DashboardErrorCode
        raise AppException(DashboardErrorCode.HUB_NOT_FOUND)
    return success(result)


@dashboard_router.delete("/stores/{store_id}/hubs/{hub_id}")
def unregister_hub(
    store_id: UUID,
    hub_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: UnregisterHubUsecase = Depends(get_unregister_hub_usecase),
):
    count = usecase.execute(hub_id, store_id)
    return success({"unpaired_nodes": count})


# --- 미배정/미등록 ---

@dashboard_router.get("/stores/{store_id}/nodes/unassigned")
def list_unassigned_nodes(
    store_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: ListUnassignedNodesUsecase = Depends(get_list_unassigned_nodes_usecase),
):
    return success(usecase.execute(store_id))


@dashboard_router.get("/hubs/unregistered")
def list_unregistered_hubs(
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: ListUnregisteredHubsUsecase = Depends(get_list_unregistered_hubs_usecase),
):
    return success(usecase.execute())


# --- 설치 작업(work order) ---

@dashboard_router.post("/stores/{store_id}/work-orders")
def create_work_order(
    store_id: UUID,
    req: CreateWorkOrderRequest,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: CreateWorkOrderUsecase = Depends(get_create_work_order_usecase),
):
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


@dashboard_router.get("/work-orders")
def list_work_orders(
    status: Optional[Literal["SCHEDULED", "COMPLETED", "CANCELED"]] = Query(default=None),
    store_id: Optional[UUID] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: ListWorkOrdersUsecase = Depends(get_list_work_orders_usecase),
):
    return success(usecase.execute(status=status, store_id=store_id, limit=limit))


@dashboard_router.get("/work-orders/{work_order_id}")
def get_work_order_detail(
    work_order_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: GetWorkOrderDetailUsecase = Depends(get_work_order_detail_usecase),
):
    return success(usecase.execute(work_order_id))


@dashboard_router.post("/work-orders/{work_order_id}/complete")
def complete_work_order(
    work_order_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: CompleteWorkOrderUsecase = Depends(get_complete_work_order_usecase),
):
    return success(usecase.execute(work_order_id))


@dashboard_router.post("/work-orders/{work_order_id}/cancel")
def cancel_work_order(
    work_order_id: UUID,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: CancelWorkOrderUsecase = Depends(get_cancel_work_order_usecase),
):
    return success(usecase.execute(work_order_id))


# ── 스케줄 / 오버라이드 엔드포인트 ──────────────────────────────────────────

def _schedule_to_response(schedule: StoreSchedule) -> StoreScheduleResponse:
    return StoreScheduleResponse(
        operating=OperatingScheduleResponse(
            hours=[
                OperatingHourGroupResponse(
                    days=g.days,
                    open=g.open,
                    close=g.close,
                )
                for g in schedule.operating.hours
            ],
            special_days=[
                SpecialDayResponse(
                    date=sd.date,
                    kind=sd.kind,
                    open=sd.open,
                    close=sd.close,
                    label=sd.label,
                )
                for sd in schedule.operating.special_days
            ],
            closed_on_holidays=schedule.operating.closed_on_holidays,
        ),
        temperature=TemperatureScheduleResponse(
            default_c=schedule.temperature.default_c,
            peaks=[
                PeakPeriodResponse(
                    start=p.start,
                    end=p.end,
                    target_c=p.target_c,
                )
                for p in schedule.temperature.peaks
            ],
        ),
    )


def _override_to_response(override) -> ControlOverrideResponse:
    return ControlOverrideResponse(
        id=override.id,
        store_id=override.store_id,
        kind=override.kind,
        payload=override.payload,
        effective_from=override.effective_from,
        effective_until=override.effective_until,
        status=override.status,
    )


@dashboard_router.get(
    "/stores/{store_id}/schedule",
    response_model=SuccessResponse[StoreScheduleResponse],
)
def get_store_schedule(
    store_id: str,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: GetStoreScheduleUsecase = Depends(get_get_store_schedule_usecase),
):
    schedule = usecase.execute(store_id)
    return success(_schedule_to_response(schedule))


@dashboard_router.put(
    "/stores/{store_id}/schedule",
    response_model=SuccessResponse[StoreScheduleResponse],
)
def save_store_schedule(
    store_id: str,
    req: StoreScheduleRequest,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: SaveStoreScheduleUsecase = Depends(get_save_store_schedule_usecase),
):
    saved = usecase.execute(store_id, req)
    return success(_schedule_to_response(saved))


@dashboard_router.get(
    "/stores/{store_id}/control",
    response_model=SuccessResponse[ControlStatusResponse],
)
def get_control_status(
    store_id: str,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: GetControlStatusUsecase = Depends(get_get_control_status_usecase),
):
    result = usecase.execute(store_id)
    return success(
        ControlStatusResponse(
            phase=result.phase,
            active_overrides=[_override_to_response(o) for o in result.active_overrides],
            scheduled_overrides=[_override_to_response(o) for o in result.scheduled_overrides],
            zones=[ZoneSummaryResponse(name=z["name"], temp=z["temp"]) for z in result.zones],
        )
    )


@dashboard_router.get(
    "/stores/{store_id}/control/overrides",
    response_model=SuccessResponse[list[ControlOverrideResponse]],
)
def list_overrides(
    store_id: str,
    status: Optional[str] = None,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: ManageOverrideUsecase = Depends(get_manage_override_usecase),
):
    statuses = [status] if status else []
    overrides = usecase.list_overrides(store_id, statuses)
    return success([_override_to_response(o) for o in overrides])


@dashboard_router.post(
    "/stores/{store_id}/control/overrides",
    response_model=SuccessResponse[ControlOverrideResponse],
)
def create_override(
    store_id: str,
    req: CreateOverrideRequest,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: ManageOverrideUsecase = Depends(get_manage_override_usecase),
):
    override = usecase.create(store_id, req)
    return success(_override_to_response(override))


@dashboard_router.delete(
    "/stores/{store_id}/control/overrides/{override_id}",
    response_model=SuccessResponse[ControlOverrideResponse],
)
def cancel_override(
    store_id: str,
    override_id: str,
    _admin: DashboardAdminSession = Security(get_dashboard_admin_session),
    usecase: ManageOverrideUsecase = Depends(get_manage_override_usecase),
):
    override = usecase.cancel(store_id, override_id)
    return success(_override_to_response(override))
