from typing import Optional

from fastapi import APIRouter, Depends, Query

from app.common.dependencies import (
    get_create_mobile_feedback_usecase,
    get_current_session,
    get_current_settings_session,
    get_mobile_home_usecase,
    get_mobile_recent_events_usecase,
    get_mobile_settings_usecase,
    get_update_mobile_business_hours_usecase,
    get_update_mobile_temperature_range_usecase,
)
from app.common.response import success
from app.core.adapters.inbound.dto.mobile_request import (
    BusinessHoursRequest,
    FeedbackRequest,
    TemperatureRangeRequest,
)
from app.core.adapters.inbound.dto.mobile_response import (
    BusinessHoursOverrideResponse,
    BusinessHoursResponse,
    BusinessHoursUpdateResponse,
    FeedbackResponse,
    MobileHomeResponse,
    MobileSettingsResponse,
    RecentEventsResponse,
    SuccessResponse,
    TemperatureRangeResponse,
    TemperatureRangeUpdateResponse,
)
from app.core.application import (
    CreateMobileFeedbackUsecase,
    CurrentSession,
    GetMobileHomeUsecase,
    GetMobileRecentEventsUsecase,
    GetMobileSettingsUsecase,
    UpdateMobileBusinessHoursUsecase,
    UpdateMobileTemperatureRangeUsecase,
)

mobile_router = APIRouter(prefix="/mobile", tags=["mobile"])


@mobile_router.get("/home", response_model=SuccessResponse[MobileHomeResponse])
def get_mobile_home(
    session: CurrentSession = Depends(get_current_session),
    usecase: GetMobileHomeUsecase = Depends(get_mobile_home_usecase),
):
    return success(usecase.execute(session))


@mobile_router.post("/feedback", response_model=SuccessResponse[FeedbackResponse])
def create_mobile_feedback(
    request: FeedbackRequest,
    session: CurrentSession = Depends(get_current_session),
    usecase: CreateMobileFeedbackUsecase = Depends(get_create_mobile_feedback_usecase),
):
    feedback = usecase.execute(session, request)
    return success(
        FeedbackResponse(
            feedback_id=str(feedback.id),
            created_at=feedback.created_at.isoformat(),
        )
    )


@mobile_router.get("/recent-events", response_model=SuccessResponse[RecentEventsResponse])
def get_mobile_recent_events(
    limit: int = Query(default=20, ge=1, le=50),
    cursor: Optional[str] = None,
    session: CurrentSession = Depends(get_current_session),
    usecase: GetMobileRecentEventsUsecase = Depends(get_mobile_recent_events_usecase),
):
    return success(usecase.execute(session, limit, cursor))


@mobile_router.get("/settings", response_model=SuccessResponse[MobileSettingsResponse])
def get_mobile_settings(
    session: CurrentSession = Depends(get_current_settings_session),
    usecase: GetMobileSettingsUsecase = Depends(get_mobile_settings_usecase),
):
    settings = usecase.execute(session)
    temperature_range = None
    if settings.temperature_range is not None:
        temperature_range = TemperatureRangeResponse(
            min_c=settings.temperature_range.min_c,
            max_c=settings.temperature_range.max_c,
        )
    business_hours = None
    if settings.business_hours is not None:
        business_hours = _business_hours_response(settings.business_hours)
    return success(
        MobileSettingsResponse(
            temperature_range=temperature_range,
            business_hours=business_hours,
        )
    )


@mobile_router.put(
    "/settings/temperature-range",
    response_model=SuccessResponse[TemperatureRangeUpdateResponse],
)
def update_mobile_temperature_range(
    request: TemperatureRangeRequest,
    session: CurrentSession = Depends(get_current_settings_session),
    usecase: UpdateMobileTemperatureRangeUsecase = Depends(get_update_mobile_temperature_range_usecase),
):
    temperature_range = usecase.execute(session, request)
    return success(
        TemperatureRangeUpdateResponse(
            temperature_range=TemperatureRangeResponse(
                min_c=temperature_range.min_c,
                max_c=temperature_range.max_c,
            ),
            message="다음 자동제어 판단부터 반영됩니다",
        )
    )


@mobile_router.put(
    "/settings/business-hours",
    response_model=SuccessResponse[BusinessHoursUpdateResponse],
)
def update_mobile_business_hours(
    request: BusinessHoursRequest,
    session: CurrentSession = Depends(get_current_settings_session),
    usecase: UpdateMobileBusinessHoursUsecase = Depends(get_update_mobile_business_hours_usecase),
):
    business_hours = usecase.execute(session, request)
    return success(
        BusinessHoursUpdateResponse(
            business_hours=_business_hours_response(business_hours),
            message="다음 자동제어 판단부터 반영됩니다",
        )
    )


def _business_hours_response(business_hours: dict) -> BusinessHoursResponse:
    weekly = business_hours.get("weekly") or {}
    return BusinessHoursResponse(
        weekly=weekly,
        overrides=[
            BusinessHoursOverrideResponse(
                date=str(override["date"]),
                closed=override.get("closed"),
                reason=override.get("reason"),
                open=override.get("open"),
                close=override.get("close"),
            )
            for override in business_hours.get("overrides", [])
        ],
    )
