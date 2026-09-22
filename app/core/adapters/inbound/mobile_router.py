"""모바일 앱용 인바운드 HTTP 어댑터.

목적: 그린고래 매장 모바일 앱의 홈/피드백/최근이벤트/설정/존 목록/존 운영모드/존 시간표
  조회·편집/존 실측 시계열/존 설정값 계단/피드백 확장 API를 노출한다.
핵심 책임: HTTP 요청 수신 → 세션 인증·파라미터 검증(Query 제약) → 해당 유스케이스
  실행 → 표준 success 봉투로 감싸 반환.
주요 협력자: app.core.application의 유스케이스와 MobileSession, inbound DTO(요청).
  실제 유스케이스·세션 인스턴스는 app.common.dependencies의 DI 팩토리가 주입.

NOTE **`response_model` 은 명세용이지 필터가 아니다.** `success()` 가 JSONResponse 를 직접
돌려주므로 FastAPI 의 응답 검증을 타지 않는다 — 응용층이 돌려준 것이 **그대로** 나간다.
그래서 밖으로 내보낼 모양을 좁히는 책임은 여기가 아니라 응용층의 Result 에 있다. 이 파일의
라우트는 전부 그 규율을 따른다 — 열셋 다 Result 를 그대로 `success()` 로 흘리고, 라우터가
필드를 손으로 옮겨 담는 자리가 하나도 없다.

열둘은 유스케이스가 낸 Result 를 곧장 흘리고, 존 목록 하나만 그것을 채널용 Result 로 한 번
접는다(`MobileZoneListResult.of`). 접는 코드는 그 Result 자신이 가지므로 여기서 하는 일은
여전히 통과시키는 것뿐이다 — 왜 접는지는 그 타입의 docstring 에 있다.
"""

from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime

from app.common.dependencies import (
    get_create_feedback_usecase,
    get_current_session,
    get_expand_feedback_usecase,
    get_current_settings_session,
    get_mobile_home_usecase,
    get_mobile_list_zones_usecase,
    get_recent_events_usecase,
    get_mobile_settings_usecase,
    get_save_zone_schedule_usecase,
    get_set_zone_operation_mode_usecase,
    get_update_mobile_business_hours_usecase,
    get_update_mobile_temperature_range_usecase,
    get_zone_readings_usecase,
    get_zone_schedule_usecase,
    get_zone_setpoint_history_usecase,
)
from app.common.response import success
from app.core.adapters.inbound.zone_schedule_ops import build_zone_schedule_ops
from app.core.adapters.inbound.dto.mobile_request import (
    BusinessHoursRequest,
    ExpandFeedbackRequest,
    FeedbackRequest,
    SaveMobileZoneScheduleRequest,
    SetOperationModeRequest,
    TemperatureRangeRequest,
)

# Result 는 배럴로 재수출하지 않는다 — 그 usecase 곁의 라우터만 응답 모양으로 쓴다.
from app.core.application.store.settings.get_store_settings_usecase import StoreSettingsResult
from app.core.application.store.settings.update_store_business_hours_usecase import (
    BusinessHoursUpdateResult,
)
from app.core.application.store.settings.update_store_temperature_range_usecase import (
    TemperatureRangeUpdateResult,
)
from app.core.adapters.inbound.dto.mobile_response import (
    SuccessResponse,
)
from app.core.application.feedback.create_feedback_usecase import FeedbackReceiptResult
from app.core.application.zone.schedule.expand_feedback_usecase import FeedbackExpandResult
from app.core.application.insights.get_recent_events_usecase import RecentEventsPageResult
from app.core.application.zone.mode.set_zone_operation_mode_usecase import ZoneOperationModeResult
from app.core.application.zone.readings.get_zone_readings_usecase import (
    ReadingInterval,
    ZoneReadingSeriesResult,
)
from app.core.application.zone.result.zone_schedule_result import ZoneScheduleResult
from app.core.application.zone.schedule.get_zone_setpoint_history_usecase import (
    ZoneSetpointHistoryResult,
)
from app.core.application.zone.zone.list_zones_usecase import MobileZoneListResult
from app.core.application.store.store.get_mobile_home_usecase import MobileHomeResult
from app.core.application import (
    CreateFeedbackUsecase,
    ExpandFeedbackUsecase,
    MobileSession,
    GetMobileHomeUsecase,
    GetRecentEventsUsecase,
    GetStoreSettingsUsecase,
    GetZoneReadingsUsecase,
    GetZoneScheduleUsecase,
    GetZoneSetpointHistoryUsecase,
    ListZonesUsecase,
    SaveZoneScheduleUsecase,
    SetZoneOperationModeUsecase,
    UpdateStoreBusinessHoursUsecase,
    UpdateStoreTemperatureRangeUsecase,
)
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause

mobile_router = APIRouter(prefix="/mobile", tags=["mobile"])


@mobile_router.get("/home", response_model=SuccessResponse[MobileHomeResult])
def get_mobile_home(
    session: MobileSession = Depends(get_current_session),
    usecase: GetMobileHomeUsecase = Depends(get_mobile_home_usecase),
):
    return success(usecase.execute(session=session))


@mobile_router.post("/feedback", response_model=SuccessResponse[FeedbackReceiptResult])
def create_mobile_feedback(
    request: FeedbackRequest,
    session: MobileSession = Depends(get_current_session),
    usecase: CreateFeedbackUsecase = Depends(get_create_feedback_usecase),
):
    # zone_id·hold_minutes 는 선택이다 — 앱이 안 실으면 None 이 그대로 내려가 존 없이 접수되거나
    # 그 요일 끝까지 조정한다.
    return success(usecase.execute(session, request.type, request.zone_id, hold_minutes=request.hold_minutes))


@mobile_router.get("/recent-events", response_model=SuccessResponse[RecentEventsPageResult])
def get_mobile_recent_events(
    # 페이지 크기 방어: 1~50으로 제한해 과도한 조회를 입구에서 차단.
    limit: int = Query(default=20, ge=1, le=50),
    cursor: Optional[str] = None,
    session: MobileSession = Depends(get_current_session),
    usecase: GetRecentEventsUsecase = Depends(get_recent_events_usecase),
):
    return success(usecase.execute(session, limit, cursor))


@mobile_router.get("/settings", response_model=SuccessResponse[StoreSettingsResult])
def get_mobile_settings(
    # 설정 계열은 일반 세션과 다른 권한 범위(get_current_settings_session)를 요구한다.
    session: MobileSession = Depends(get_current_settings_session),
    usecase: GetStoreSettingsUsecase = Depends(get_mobile_settings_usecase),
):
    return success(usecase.execute(session=session))


@mobile_router.put(
    "/settings/temperature-range",
    response_model=SuccessResponse[TemperatureRangeUpdateResult],
)
def update_mobile_temperature_range(
    request: TemperatureRangeRequest,
    session: MobileSession = Depends(get_current_settings_session),
    usecase: UpdateStoreTemperatureRangeUsecase = Depends(get_update_mobile_temperature_range_usecase),
):
    return success(usecase.execute(session=session, min_c=request.min_c, max_c=request.max_c))


@mobile_router.put(
    "/settings/business-hours",
    response_model=SuccessResponse[BusinessHoursUpdateResult],
)
def update_mobile_business_hours(
    request: BusinessHoursRequest,
    session: MobileSession = Depends(get_current_settings_session),
    usecase: UpdateStoreBusinessHoursUsecase = Depends(get_update_mobile_business_hours_usecase),
):
    return success(usecase.execute(session=session, weekly=request.weekly, overrides=request.overrides))


# 존 목록은 앱이 `zone_id` 를 얻는 **유일한 길**이다 — 피드백에 실을 존도, 모드 전환 경로의
# `{zone_id}` 도 여기서 온다. 매장을 경로에 두지 않는 것은 사장님이 자기 매장 하나만 보기
# 때문이고(대시보드는 반대로 `/stores/{store_id}/zones` 다), 그래서 유즈케이스에 넘길 매장은
# 세션에서 나온다.


@mobile_router.get("/zones", response_model=SuccessResponse[MobileZoneListResult])
def list_mobile_zones(
    session: MobileSession = Depends(get_current_session),
    usecase: ListZonesUsecase = Depends(get_mobile_list_zones_usecase),
):
    # 유즈케이스는 채널을 모른다 — 세션의 매장을 접어 넘기고, 나온 목록을 점주 앱 모양으로
    # 좁혀 흘린다. 좁히는 코드는 그 Result 가 가진다(`MobileZoneListResult` docstring).
    return success(MobileZoneListResult.of(usecase.execute(store_id=UUID(session.store_id))))


# 모드 전환은 **존 자원 아래 한 자리**다(`/zones/{zone_id}/operation-mode`). 전용 라우터
# 파일을 만들지 않는다 — 이 레포는 라우터를 client-surface(dashboard/mobile/device) 단위로만
# 가른다. 이 창구가 모바일에 있는 것은 자동/수동을 고르는 사람이 사장님이어서다. `PUT` 이
# 아니라 `POST` 인 것은 이 요청이 상태를 통째로 갈아 끼우는 것이 아니라 지시를 하나 쌓는
# 것이기 때문이다 — 같은 요청을 두 번 보내면 지시도 두 건이다.


@mobile_router.post(
    "/zones/{zone_id}/operation-mode",
    response_model=SuccessResponse[ZoneOperationModeResult],
)
def set_zone_operation_mode(
    zone_id: UUID,
    request: SetOperationModeRequest,
    session: MobileSession = Depends(get_current_session),
    usecase: SetZoneOperationModeUsecase = Depends(get_set_zone_operation_mode_usecase),
):
    # 매장 경계는 세션이 진다 — 경로에 매장이 없고, 그 존이 이 매장 것인지는 유즈케이스가
    # 세션으로 확인한다(`CreateFeedbackUsecase` 와 같은 자리).
    return success(usecase.execute(session=session, zone_id=zone_id, mode=request.mode, until=request.until))


@mobile_router.get(
    "/zones/{zone_id}/schedule",
    response_model=SuccessResponse[ZoneScheduleResult],
)
def get_mobile_zone_schedule(
    zone_id: UUID,
    session: MobileSession = Depends(get_current_session),
    usecase: GetZoneScheduleUsecase = Depends(get_zone_schedule_usecase),
):
    # 매장 경계는 세션이 진다 — 유즈케이스는 받은 `store_id` 의 출처를 모르므로, 여기서
    # 세션 밖의 값을 넘기면 남의 매장 존 시간표가 열린다.
    return success(usecase.execute(store_id=UUID(session.store_id), zone_id=zone_id))


# 통계 탭 그래프는 **창구 하나**다 — 온도와 습도를 함께 싣는다(앱·서버 합의 2026-09-14).
# 갈라 두면 칩 하나로 즉시 전환되는 그 둘이 전환할 때마다 왕복을 한 번씩 만든다.
#
# 창은 `from`·`to` 로 받는다. `from` 이 파이썬 예약어라 함수 인자 이름은 `start`·`end` 고
# `alias` 가 밖으로 나가는 철자를 든다. 타입이 `AwareDatetime` 인 것은 오프셋 없는 시각이
# **모양**의 문제라서다 — 어느 순간인지가 안 정해지면 창을 잴 수조차 없다. 그래서 422 고,
# 창이 뒤집혔거나 너무 넓은 것(값 규칙)은 안쪽이 400 으로 접는다
# (`SetOperationModeRequest.until` 이 같은 축으로 갈린 자리다).
#
# 눈금는 셋으로 닫힌 Enum 이라 그 밖의 값은 FastAPI 가 422 로 접는다 — 이 창구에
# 손으로 쓴 판정이 없는 이유다. 기본값을 1시간으로 둔 것은 통계 탭이 처음 열릴 때 그리는
# 창이 하루라서다.


@mobile_router.get(
    "/zones/{zone_id}/readings",
    response_model=SuccessResponse[ZoneReadingSeriesResult],
)
def get_mobile_zone_readings(
    zone_id: UUID,
    start: AwareDatetime = Query(alias="from"),
    end: AwareDatetime = Query(alias="to"),
    interval: ReadingInterval = Query(default=ReadingInterval.HOUR_1),
    session: MobileSession = Depends(get_current_session),
    usecase: GetZoneReadingsUsecase = Depends(get_zone_readings_usecase),
):
    # 매장 경계는 세션이 진다 — 유즈케이스는 받은 `store_id` 의 출처를 모르므로, 여기서
    # 세션 밖의 값을 넘기면 남의 매장 존의 실측이 열린다(위 시간표 조회와 같은 자리).
    return success(
        usecase.execute(
            store_id=UUID(session.store_id),
            zone_id=zone_id,
            start=start,
            end=end,
            interval=interval,
        )
    )


# 계단 오버레이는 실측과 **창구를 가른다** — 저쪽은 창과 눈금으로 폭이 정해지는 표본
# 배열이고 이것은 시각과 값이 불규칙한 전환점 목록이다. 넓은 창에서는 계단을 아예 안
# 그리므로 매번 함께 실어 보내면 대부분 버려지고, 한 창구로 합치면 `interval` 이 두 축에
# 서로 다른 뜻으로 걸린다.
#
# 창은 위 실측 창구와 같은 철자(`from`·`to`·`AwareDatetime`)로 받는다 — 같은 화면의 같은
# 창이라 철자가 갈리면 앱이 창구마다 다른 규칙을 배운다. **눈금는 안 받는다**: 계단은
# 전환점이 있는 자리에만 서므로 접을 눈금이 없다. 창 상한(이틀)은 안쪽이 400 으로 접는다.


@mobile_router.get(
    "/zones/{zone_id}/setpoint-history",
    response_model=SuccessResponse[ZoneSetpointHistoryResult],
)
def get_mobile_zone_setpoint_history(
    zone_id: UUID,
    start: AwareDatetime = Query(alias="from"),
    end: AwareDatetime = Query(alias="to"),
    session: MobileSession = Depends(get_current_session),
    usecase: GetZoneSetpointHistoryUsecase = Depends(get_zone_setpoint_history_usecase),
):
    # 매장 경계는 세션이 진다 — 유즈케이스는 받은 `store_id` 의 출처를 모르므로, 여기서
    # 세션 밖의 값을 넘기면 남의 매장 존의 설정 이력이 열린다(위 실측 조회와 같은 자리).
    return success(
        usecase.execute(
            store_id=UUID(session.store_id),
            zone_id=zone_id,
            start=start,
            end=end,
        )
    )


@mobile_router.patch(
    "/zones/{zone_id}/schedule",
    response_model=SuccessResponse[ZoneScheduleResult],
)
def save_mobile_zone_schedule(
    zone_id: UUID,
    request: SaveMobileZoneScheduleRequest,
    session: MobileSession = Depends(get_current_session),
    usecase: SaveZoneScheduleUsecase = Depends(get_save_zone_schedule_usecase),
):
    # 매장 경계와 행위자는 세션이 진다 — 유즈케이스는 받은 `store_id` 의 출처를 모르므로, 여기서
    # 세션 밖의 값을 넘기면 남의 매장 존 시간표에 저장된다. 모양 규칙 거절을 응답으로 옮기는
    # 일은 `build_zone_schedule_ops` 가 진다.
    ops = build_zone_schedule_ops(request.ops)

    return success(
        usecase.execute(
            actor_member_id=UUID(session.member_id),
            store_id=UUID(session.store_id),
            zone_id=zone_id,
            ops=ops,
            cause=ScheduleChangeCause.OWNER,
        )
    )


# 확장은 **사장님이 값을 바꾸는 길** 가운데 하나다(나머지가 춥다·더워요와 위의 시간표 편집).
# 시간표 편집은 대시보드에서는 운영자가, 여기서는 사장님이 같은 `SaveZoneScheduleUsecase` 로
# 하고 이력의 까닭(`OPERATOR`·`OWNER`)으로 갈린다. `POST` 인 것은 상태를 통째로 갈아
# 끼우는 것이 아니라 **한 번의 조작**을 쌓기 때문이다.
#
# 경로가 `/feedback/{feedback_id}` 아래인 것은 승인의 주어가 **방금 누른 피드백**이라서다 —
# 무엇을 번지게 할지는 그 피드백이 남긴 이력 묶음이 정하고, 그 묶음 id 는 본문으로 받는다.


@mobile_router.post(
    "/feedback/{feedback_id}/expand",
    response_model=SuccessResponse[FeedbackExpandResult],
)
def expand_mobile_feedback(
    feedback_id: UUID,
    request: ExpandFeedbackRequest,
    session: MobileSession = Depends(get_current_session),
    usecase: ExpandFeedbackUsecase = Depends(get_expand_feedback_usecase),
):
    # 매장 경계는 세션이 진다 — 경로에 매장이 없고, 그 피드백·묶음이 이 매장 것인지는
    # 유즈케이스가 세션으로 확인한다(`CreateFeedbackUsecase` 와 같은 자리).
    return success(usecase.execute(session=session, feedback_id=feedback_id, group_id=request.group_id))
