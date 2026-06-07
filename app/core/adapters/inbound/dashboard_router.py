from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.common.dependencies import (
    get_dashboard_admin_session,
    get_dashboard_commands_logs_usecase,
    get_dashboard_manual_control_usecase,
    get_dashboard_savings_estimate_usecase,
    get_dashboard_sensor_reading_logs_usecase,
    get_dashboard_store_detail_usecase,
    get_dashboard_store_lists_usecase,
)
from app.core.adapters.inbound.dto.dashboard_request import ManualControlRequest
from app.core.adapters.inbound.dto.dashboard_response import (
    CommandLogResponse,
    CommandLogsResponse,
    DashboardAirconResponse,
    DashboardDeviceSummaryResponse,
    DashboardHubResponse,
    DashboardNodeResponse,
    DashboardPolicySummaryResponse,
    DashboardStoreDetailResponse,
    DashboardStoreListsResponse,
    DashboardStoreSummaryResponse,
    ManualControlResponse,
    SavingsEstimateResponse,
    SensorReadingLogResponse,
    SensorReadingLogsResponse,
    SuccessResponse,
)
from app.core.application import (
    GetCommandsLogsUsecase,
    GetSavingsEstimateUsecase,
    GetSensorReadingLogsUsecase,
    GetStoreDetailUsecase,
    GetStoreListsUsecase,
    ManualControlUsecase,
)
from app.core.ports.dashboard_auth import DashboardAdminSession

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@dashboard_router.get("/stores", response_model=SuccessResponse[DashboardStoreListsResponse])
def get_store_lists(
    _admin: DashboardAdminSession = Depends(get_dashboard_admin_session),
    usecase: GetStoreListsUsecase = Depends(get_dashboard_store_lists_usecase),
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
                    latest_metric=None,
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
    _admin: DashboardAdminSession = Depends(get_dashboard_admin_session),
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
            latest_metric=None,
            aircons=[
                DashboardAirconResponse(
                    id=aircon.id,
                    name=aircon.name,
                    brand=aircon.brand,
                    protocol=aircon.protocol,
                    status=aircon.status,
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
    _admin: DashboardAdminSession = Depends(get_dashboard_admin_session),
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
    _admin: DashboardAdminSession = Depends(get_dashboard_admin_session),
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
    admin: DashboardAdminSession = Depends(get_dashboard_admin_session),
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
    _admin: DashboardAdminSession = Depends(get_dashboard_admin_session),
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
