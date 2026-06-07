from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query

from app.common.dependencies import (
    get_aircon_detail_usecase,
    get_create_aircon_usecase,
    get_dashboard_commands_logs_usecase,
    get_dashboard_manual_control_usecase,
    get_dashboard_savings_estimate_usecase,
    get_dashboard_sensor_reading_logs_usecase,
    get_dashboard_store_detail_usecase,
    get_dashboard_store_lists_usecase,
    get_delete_aircon_usecase,
    get_hub_detail_usecase,
    get_list_aircons_usecase,
    get_list_hubs_usecase,
    get_list_unassigned_nodes_usecase,
    get_list_unregistered_hubs_usecase,
    get_pair_nodes_usecase,
    get_register_hub_usecase,
    get_unpair_node_usecase,
    get_unregister_hub_usecase,
)
from app.common.response import success
from app.core.adapters.inbound.dto.dashboard_request import (
    CreateAirconRequest,
    ManualControlRequest,
    PairNodesRequest,
    RegisterHubRequest,
)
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
from app.core.application.dashboard import (
    CreateAirconUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetHubDetailUsecase,
    ListAirconsUsecase,
    ListHubsUsecase,
    ListUnassignedNodesUsecase,
    ListUnregisteredHubsUsecase,
    PairNodesUsecase,
    RegisterHubUsecase,
    UnpairNodeUsecase,
    UnregisterHubUsecase,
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


# --- 에어컨 CRUD ---

@dashboard_router.get("/stores/{store_id}/aircons")
def list_aircons(store_id: str, usecase: ListAirconsUsecase = Depends(get_list_aircons_usecase)):
    return success(usecase.execute(UUID(store_id)))


@dashboard_router.post("/stores/{store_id}/aircons")
def create_aircon(store_id: str, req: CreateAirconRequest, usecase: CreateAirconUsecase = Depends(get_create_aircon_usecase)):
    result = usecase.execute(UUID(store_id), req.name, req.brand, req.protocol, req.rated_kw, req.model, req.install_location)
    return success(result)


@dashboard_router.get("/stores/{store_id}/aircons/{aircon_id}")
def get_aircon_detail(store_id: str, aircon_id: str, usecase: GetAirconDetailUsecase = Depends(get_aircon_detail_usecase)):
    result = usecase.execute(UUID(store_id), UUID(aircon_id))
    if result is None:
        from app.common.error import AppException, DashboardErrorCode
        raise AppException(DashboardErrorCode.AIRCON_NOT_FOUND)
    return success(result)


@dashboard_router.delete("/stores/{store_id}/aircons/{aircon_id}")
def delete_aircon(store_id: str, aircon_id: str, usecase: DeleteAirconUsecase = Depends(get_delete_aircon_usecase)):
    count = usecase.execute(UUID(store_id), UUID(aircon_id))
    return success({"unpaired_nodes": count})


# --- 노드 페어링 ---

@dashboard_router.patch("/stores/{store_id}/aircons/{aircon_id}/nodes")
def pair_nodes(store_id: str, aircon_id: str, req: PairNodesRequest, usecase: PairNodesUsecase = Depends(get_pair_nodes_usecase)):
    nodes = [{"node_type": n["node_type"], "node_id": UUID(n["node_id"])} for n in req.nodes]
    usecase.execute(UUID(aircon_id), nodes)
    return success()


@dashboard_router.delete("/stores/{store_id}/aircons/{aircon_id}/nodes/{node_id}")
def unpair_node(store_id: str, aircon_id: str, node_id: str, usecase: UnpairNodeUsecase = Depends(get_unpair_node_usecase)):
    usecase.execute(UUID(node_id), UUID(aircon_id))
    return success()


# --- 허브 관리 ---

@dashboard_router.get("/stores/{store_id}/hubs")
def list_hubs(store_id: str, usecase: ListHubsUsecase = Depends(get_list_hubs_usecase)):
    return success(usecase.execute(UUID(store_id)))


@dashboard_router.post("/stores/{store_id}/hubs")
def register_hub(store_id: str, req: RegisterHubRequest, usecase: RegisterHubUsecase = Depends(get_register_hub_usecase)):
    result = usecase.execute(req.mac_address, UUID(store_id), req.name)
    return success(result)


@dashboard_router.get("/stores/{store_id}/hubs/{hub_id}")
def get_hub_detail(store_id: str, hub_id: str, usecase: GetHubDetailUsecase = Depends(get_hub_detail_usecase)):
    result = usecase.execute(UUID(store_id), UUID(hub_id))
    if result is None:
        from app.common.error import AppException, DashboardErrorCode
        raise AppException(DashboardErrorCode.HUB_NOT_FOUND)
    return success(result)


@dashboard_router.delete("/stores/{store_id}/hubs/{hub_id}")
def unregister_hub(store_id: str, hub_id: str, usecase: UnregisterHubUsecase = Depends(get_unregister_hub_usecase)):
    count = usecase.execute(UUID(hub_id), UUID(store_id))
    return success({"unpaired_nodes": count})


# --- 미배정/미등록 ---

@dashboard_router.get("/stores/{store_id}/nodes/unassigned")
def list_unassigned_nodes(store_id: str, usecase: ListUnassignedNodesUsecase = Depends(get_list_unassigned_nodes_usecase)):
    return success(usecase.execute(UUID(store_id)))


@dashboard_router.get("/hubs/unregistered")
def list_unregistered_hubs(usecase: ListUnregisteredHubsUsecase = Depends(get_list_unregistered_hubs_usecase)):
    return success(usecase.execute())
