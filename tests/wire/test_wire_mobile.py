"""mobile_router 6개 엔드포인트의 wire 스냅샷.

mobile은 6개 전부 `response_model=SuccessResponse[...]`가 선언돼 있지만, 라우터가
success()로 JSONResponse를 직접 돌려주므로 그 스키마는 런타임에 돌지 않는다.
그래서 /home과 /recent-events처럼 유스케이스가 **dict를 그대로 흘려보내는** 엔드포인트는
DTO(MobileHomeResponse 등)가 아니라 dict의 키 순서가 그대로 wire에 나간다.
"""

from __future__ import annotations

from app.common.dependencies import (
    get_create_mobile_feedback_usecase,
    get_mobile_home_usecase,
    get_mobile_recent_events_usecase,
    get_mobile_settings_usecase,
    get_update_mobile_business_hours_usecase,
    get_update_mobile_temperature_range_usecase,
)
from app.common.error import AppException, MobileErrorCode
from app.core.domain.models.control.values.temperature_range import TemperatureRange
from app.core.domain.models.feedback.comfort_feedback import ComfortFeedback
from app.core.ports.contracts.store import StoreSettingsView

from tests.wire.conftest import (
    AIRCON_UUID,
    DT,
    DT_ISO,
    MEMBER_UUID,
    STORE_ID,
    STORE_UUID,
    assert_wire,
    stub,
)

WEEKLY = {
    "mon": {"open": "09:00", "close": "22:00"},
    "tue": {"open": "09:00", "close": "22:00"},
    "wed": {"open": "09:00", "close": "22:00"},
    "thu": {"open": "09:00", "close": "22:00"},
    "fri": {"open": "09:00", "close": "23:00"},
    "sat": {"open": "10:00", "close": "23:00"},
    "sun": None,
}
OVERRIDES = [{"date": "2026-07-15", "closed": True, "reason": "정기휴무", "open": None, "close": None}]


def test_wire_mobile_home(wire_app, client):
    stub(
        wire_app,
        get_mobile_home_usecase,
        {
            "store": {"id": STORE_ID, "name": "본죽 안양성원점"},
            "automation": {"status": "running", "label": "자동제어 중", "pause_reflected_at": None},
            "sensor_status": {
                "temperature_c": 25.1,
                "humidity_percent": 48.0,
                "last_sensor_seen_at": DT_ISO,
            },
            "comfort": {"status": "comfortable", "message": "쾌적함을 유지하며 운영 중입니다"},
            "control": {"last_applied_at": DT_ISO},
            "freshness": {
                "status": "fresh",
                "last_sensor_seen_at": DT_ISO,
                "server_time": DT_ISO,
                "message": None,
            },
            "savings_estimate": {
                "period": "today",
                "estimated_kwh": 1.0,
                "avoided_runtime_min": 30,
                "rated_power_kw": 2.5,
                "ac_count": 2,
                "confidence": "low",
                "method": "control_decision_reasoning_based",
                "basis": "ACK 된 자동제어 판단 기준 추정",
                "is_metered": False,
            },
            "quick_alert": None,
            "zones": [
                {
                    "id": str(AIRCON_UUID),
                    "name": "1층 홀",
                    "temperature_c": 25.5,
                    "humidity_percent": 47.0,
                    "co2_ppm": None,
                    "comfort_status": "comfortable",
                    "automation_status": "running",
                    "last_sensor_seen_at": DT_ISO,
                }
            ],
            "server_time": DT_ISO,
        },
    )

    response = client.get("/api/v1/mobile/home")

    assert_wire("mobile_home", response)


def test_wire_mobile_feedback(wire_app, client):
    stub(
        wire_app,
        get_create_mobile_feedback_usecase,
        ComfortFeedback(
            id=AIRCON_UUID,
            store_id=STORE_UUID,
            member_id=MEMBER_UUID,
            feedback_type="TOO_COLD",
            created_at=DT,
        ),
    )

    response = client.post("/api/v1/mobile/feedback", json={"type": "cold"})

    # 라우터가 도메인 엔티티를 FeedbackResponse(feedback_id/created_at)로 좁혀 내보낸다.
    assert_wire("mobile_feedback", response)


def test_wire_mobile_recent_events(wire_app, client):
    stub(
        wire_app,
        get_mobile_recent_events_usecase,
        {
            "items": [
                {
                    "id": "019700aa-0000-7000-8000-0000000000e1",
                    "event_type": "automation_applied",
                    "created_at": DT_ISO,
                    "location": None,
                    "action": "자동제어가 냉방 24℃로 설정",
                    "status": "reflected",
                    "title": "자동제어 적용",
                    "body": "자동제어가 냉방 온도를 24℃로 설정했습니다.",
                    "detail_rows": [
                        {"label": "동작", "value": "자동제어가 냉방 24℃로 설정"},
                        {"label": "상태", "value": "반영됨"},
                    ],
                }
            ],
            "next_cursor": None,
        },
    )

    response = client.get("/api/v1/mobile/recent-events")

    assert_wire("mobile_recent_events", response)


def test_wire_mobile_settings(wire_app, client):
    stub(
        wire_app,
        get_mobile_settings_usecase,
        StoreSettingsView(
            temperature_range=TemperatureRange(min_c=22.0, max_c=26.0),
            business_hours={"weekly": WEEKLY, "overrides": OVERRIDES},
        ),
    )

    response = client.get("/api/v1/mobile/settings")

    assert_wire("mobile_settings", response)


def test_wire_mobile_settings_unset(wire_app, client):
    # 미설정(None)을 임의 기본값으로 지어내지 않고 그대로 내보내는지 —
    # null이 나가는지 키가 생략되는지가 여기서 결정된다.
    stub(
        wire_app,
        get_mobile_settings_usecase,
        StoreSettingsView(temperature_range=None, business_hours=None),
    )

    response = client.get("/api/v1/mobile/settings")

    assert_wire("mobile_settings_unset", response)


def test_wire_mobile_update_temperature_range(wire_app, client):
    stub(
        wire_app,
        get_update_mobile_temperature_range_usecase,
        TemperatureRange(min_c=23.0, max_c=27.0),
    )

    response = client.put(
        "/api/v1/mobile/settings/temperature-range",
        json={"min_c": 23.0, "max_c": 27.0},
    )

    assert_wire("mobile_update_temperature_range", response)


def test_wire_mobile_update_business_hours(wire_app, client):
    stub(
        wire_app,
        get_update_mobile_business_hours_usecase,
        {"weekly": WEEKLY, "overrides": OVERRIDES},
    )

    response = client.put(
        "/api/v1/mobile/settings/business-hours",
        json={"weekly": WEEKLY, "overrides": [{"date": "2026-07-15", "closed": True, "reason": "정기휴무"}]},
    )

    assert_wire("mobile_update_business_hours", response)


# ── 에러 응답 ────────────────────────────────────────────────────────────────


def test_wire_mobile_settings_not_found_error(wire_app, client):
    stub(
        wire_app,
        get_mobile_settings_usecase,
        raises=AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND),
    )

    response = client.get("/api/v1/mobile/settings")

    assert_wire("mobile_settings_not_found", response, status_code=404)
