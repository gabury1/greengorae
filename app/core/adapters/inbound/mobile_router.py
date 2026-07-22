"""모바일 앱용 인바운드 HTTP 어댑터.

목적: 그린고래 매장 모바일 앱의 홈/피드백/최근이벤트/설정 API를 노출한다.
핵심 책임: HTTP 요청 수신 → 세션 인증·파라미터 검증(Query 제약) → 해당 유스케이스
  실행 → 도메인 결과를 응답 DTO로 매핑 → 표준 success 봉투로 감싸 반환.
주요 협력자: app.core.application의 유스케이스(GetMobileHome/CreateMobileFeedback/
  GetMobileRecentEvents/GetMobileSettings/UpdateMobileTemperatureRange/
  UpdateMobileBusinessHours)와 CurrentSession, 그리고 inbound DTO(요청/응답).
  실제 유스케이스·세션 인스턴스는 app.common.dependencies의 DI 팩토리가 주입.
"""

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
    GetStoreStatusSnapshotUsecase,
    GetMobileRecentEventsUsecase,
    GetStoreSettingsUsecase,
    UpdateStoreBusinessHoursUsecase,
    UpdateStoreTemperatureRangeUsecase,
)

mobile_router = APIRouter(prefix="/mobile", tags=["mobile"])


@mobile_router.get("/home", response_model=SuccessResponse[MobileHomeResponse])
def get_mobile_home(
    session: CurrentSession = Depends(get_current_session),
    usecase: GetStoreStatusSnapshotUsecase = Depends(get_mobile_home_usecase),
):
    return success(usecase.execute(session))


@mobile_router.post("/feedback", response_model=SuccessResponse[FeedbackResponse])
def create_mobile_feedback(
    request: FeedbackRequest,
    session: CurrentSession = Depends(get_current_session),
    usecase: CreateMobileFeedbackUsecase = Depends(get_create_mobile_feedback_usecase),
):
    feedback = usecase.execute(session, request)
    # 도메인 엔티티(feedback)를 그대로 노출하지 않고 응답 DTO로만 변환 —
    # id는 문자열로, 시각은 ISO8601로 직렬화해 어댑터 경계에서 표현을 고정한다.
    return success(
        FeedbackResponse(
            feedback_id=str(feedback.id),
            created_at=feedback.created_at.isoformat(),
        )
    )


@mobile_router.get("/recent-events", response_model=SuccessResponse[RecentEventsResponse])
def get_mobile_recent_events(
    # 페이지 크기 방어: 1~50으로 제한해 과도한 조회를 입구에서 차단(커서 기반 페이징).
    limit: int = Query(default=20, ge=1, le=50),
    cursor: Optional[str] = None,
    session: CurrentSession = Depends(get_current_session),
    usecase: GetMobileRecentEventsUsecase = Depends(get_mobile_recent_events_usecase),
):
    return success(usecase.execute(session, limit, cursor))


@mobile_router.get("/settings", response_model=SuccessResponse[MobileSettingsResponse])
def get_mobile_settings(
    # 설정 계열은 일반 세션과 다른 권한 범위(get_current_settings_session)를 요구한다.
    session: CurrentSession = Depends(get_current_settings_session),
    usecase: GetStoreSettingsUsecase = Depends(get_mobile_settings_usecase),
):
    settings = usecase.execute(session)
    # 온도범위/영업시간은 아직 미설정일 수 있어 None을 그대로 유지 —
    # 어댑터가 임의 기본값을 지어내지 않고 "미설정"을 있는 그대로 응답에 전달한다.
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
    usecase: UpdateStoreTemperatureRangeUsecase = Depends(get_update_mobile_temperature_range_usecase),
):
    temperature_range = usecase.execute(session, min_c=request.min_c, max_c=request.max_c)
    return success(
        TemperatureRangeUpdateResponse(
            temperature_range=TemperatureRangeResponse(
                min_c=temperature_range.min_c,
                max_c=temperature_range.max_c,
            ),
            # 즉시 반영이 아니라 다음 제어 tick부터 적용됨을 사용자에게 명시(오해 방지).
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
    usecase: UpdateStoreBusinessHoursUsecase = Depends(get_update_mobile_business_hours_usecase),
):
    business_hours = usecase.execute(session, weekly=request.weekly, overrides=request.overrides)
    return success(
        BusinessHoursUpdateResponse(
            business_hours=_business_hours_response(business_hours),
            message="다음 자동제어 판단부터 반영됩니다",
        )
    )


def _business_hours_response(business_hours: dict) -> BusinessHoursResponse:
    """영업시간 dict를 응답 DTO로 매핑하는 어댑터-로컬 헬퍼(순수 표현 변환).

    weekly/overrides 키가 없거나 None인 경우를 방어적으로 처리해, 유스케이스가
    돌려준 느슨한 dict를 안정적인 응답 스키마로 좁힌다. 비즈니스 판단은 없음.
    """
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
