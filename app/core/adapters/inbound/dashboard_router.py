from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.common.dependencies import (
    get_dashboard_commands_logs_usecase,
    get_dashboard_manual_control_usecase,
    get_dashboard_savings_estimate_usecase,
    get_dashboard_sensor_reading_logs_usecase,
    get_dashboard_store_detail_usecase,
    get_dashboard_store_lists_usecase,
)
from app.core.adapters.inbound.dto.dashboard_request import ManualControlRequest
from app.core.adapters.inbound.dto.dashboard_response import (
    CommandLogsResponse,
    DashboardStoreDetailResponse,
    DashboardStoreListsResponse,
    ManualControlResponse,
    SavingsEstimateResponse,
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

dashboard_router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@dashboard_router.get("/stores", response_model=SuccessResponse[DashboardStoreListsResponse])
def get_store_lists(
    usecase: GetStoreListsUsecase = Depends(get_dashboard_store_lists_usecase),
):
    return usecase.execute()


@dashboard_router.get("/stores/{store_id}", response_model=SuccessResponse[DashboardStoreDetailResponse])
def get_store_detail(
    store_id: str,
    usecase: GetStoreDetailUsecase = Depends(get_dashboard_store_detail_usecase),
):
    return usecase.execute(store_id)


@dashboard_router.get("/stores/{store_id}/readings", response_model=SuccessResponse[SensorReadingLogsResponse])
def get_sensor_reading_logs(
    store_id: str,
    limit: int = Query(default=100, ge=1, le=500),
    cursor: Optional[str] = None,
    usecase: GetSensorReadingLogsUsecase = Depends(get_dashboard_sensor_reading_logs_usecase),
):
    return usecase.execute(store_id, limit, cursor)


@dashboard_router.get("/stores/{store_id}/commands", response_model=SuccessResponse[CommandLogsResponse])
def get_commands_logs(
    store_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: Optional[str] = None,
    usecase: GetCommandsLogsUsecase = Depends(get_dashboard_commands_logs_usecase),
):
    return usecase.execute(store_id, limit, cursor)


@dashboard_router.post("/stores/{store_id}/commands", response_model=SuccessResponse[ManualControlResponse])
def manual_control(
    store_id: str,
    request: ManualControlRequest,
    usecase: ManualControlUsecase = Depends(get_dashboard_manual_control_usecase),
):
    return usecase.execute(store_id, request)


@dashboard_router.get(
    "/stores/{store_id}/savings-estimate",
    response_model=SuccessResponse[SavingsEstimateResponse],
)
def get_savings_estimate(
    store_id: str,
    period: str = Query(default="today"),
    usecase: GetSavingsEstimateUsecase = Depends(get_dashboard_savings_estimate_usecase),
):
    return usecase.execute(store_id, period)
