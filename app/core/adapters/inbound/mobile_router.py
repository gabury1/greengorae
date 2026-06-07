from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.common.dependencies import (
    get_create_mobile_feedback_usecase,
    get_mobile_home_usecase,
    get_mobile_recent_events_usecase,
    get_mobile_settings_usecase,
    get_update_mobile_business_hours_usecase,
    get_update_mobile_temperature_range_usecase,
)
from app.core.adapters.inbound.dto.mobile_request import (
    BusinessHoursRequest,
    FeedbackRequest,
    TemperatureRangeRequest,
)
from app.core.adapters.inbound.dto.mobile_response import (
    BusinessHoursUpdateResponse,
    FeedbackResponse,
    MobileHomeResponse,
    MobileSettingsResponse,
    RecentEventsResponse,
    SuccessResponse,
    TemperatureRangeUpdateResponse,
)
from app.core.application import (
    CreateMobileFeedbackUsecase,
    GetMobileHomeUsecase,
    GetMobileRecentEventsUsecase,
    GetMobileSettingsUsecase,
    UpdateMobileBusinessHoursUsecase,
    UpdateMobileTemperatureRangeUsecase,
)

mobile_router = APIRouter(prefix="/mobile", tags=["mobile"])


@mobile_router.get("/home", response_model=SuccessResponse[MobileHomeResponse])
def get_mobile_home(
    usecase: GetMobileHomeUsecase = Depends(get_mobile_home_usecase),
):
    return usecase.execute()


@mobile_router.post("/feedback", response_model=SuccessResponse[FeedbackResponse])
def create_mobile_feedback(
    request: FeedbackRequest,
    usecase: CreateMobileFeedbackUsecase = Depends(get_create_mobile_feedback_usecase),
):
    return usecase.execute(request)


@mobile_router.get("/recent-events", response_model=SuccessResponse[RecentEventsResponse])
def get_mobile_recent_events(
    limit: int = Query(default=20, ge=1, le=50),
    cursor: Optional[str] = None,
    usecase: GetMobileRecentEventsUsecase = Depends(get_mobile_recent_events_usecase),
):
    return usecase.execute(limit, cursor)


@mobile_router.get("/settings", response_model=SuccessResponse[MobileSettingsResponse])
def get_mobile_settings(
    usecase: GetMobileSettingsUsecase = Depends(get_mobile_settings_usecase),
):
    return usecase.execute()


@mobile_router.put(
    "/settings/temperature-range",
    response_model=SuccessResponse[TemperatureRangeUpdateResponse],
)
def update_mobile_temperature_range(
    request: TemperatureRangeRequest,
    usecase: UpdateMobileTemperatureRangeUsecase = Depends(get_update_mobile_temperature_range_usecase),
):
    return usecase.execute(request)


@mobile_router.put(
    "/settings/business-hours",
    response_model=SuccessResponse[BusinessHoursUpdateResponse],
)
def update_mobile_business_hours(
    request: BusinessHoursRequest,
    usecase: UpdateMobileBusinessHoursUsecase = Depends(get_update_mobile_business_hours_usecase),
):
    return usecase.execute(request)
