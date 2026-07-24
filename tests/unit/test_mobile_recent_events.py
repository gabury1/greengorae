from datetime import datetime, timezone

import pytest

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth import CurrentSession
from app.core.application.insights import GetMobileRecentEventsUsecase
from app.core.ports.read_models.store import RecentEventSourceView


class FakeRecentEventsRepository:
    def __init__(self, sources: list[RecentEventSourceView]):
        self.sources = sources
        self.calls = []

    def list_mobile_recent_event_sources(self, store_id: str) -> list[RecentEventSourceView]:
        self.calls.append({"store_id": store_id})
        return self.sources


def current_session() -> CurrentSession:
    return CurrentSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )


def dt(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 6, 7, hour, minute, tzinfo=timezone.utc)


def source(**overrides) -> RecentEventSourceView:
    data = {
        "source_type": "comfort_feedback",
        "source_id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a66",
        "created_at": dt(12),
        "feedback_type": "TOO_HOT",
    }
    data.update(overrides)
    return RecentEventSourceView(**data)


def test_recent_events_projects_feedback_rows_as_reflected_user_events():
    usecase = GetMobileRecentEventsUsecase(
        FakeRecentEventsRepository(
            [
                source(source_id="hot", feedback_type="TOO_HOT", created_at=dt(12)),
                source(
                    source_id="pause",
                    feedback_type="PAUSE_AUTOMATION",
                    created_at=dt(11),
                ),
            ]
        )
    )

    result = usecase.execute(current_session(), limit=20, cursor=None)

    assert result["items"][0] == {
        "id": "comfort_feedback:hot",
        "event_type": "comfort_feedback_reflected",
        "created_at": "2026-06-07T12:00:00+00:00",
        "location": None,
        "action": "더워요 요청 반영",
        "status": "reflected",
        "title": "더워요 요청이 반영됐습니다",
        "body": "더워요 요청이 시스템에 반영됐습니다.",
        "detail_rows": [
            {"label": "발생 시각", "value": "2026-06-07T12:00:00+00:00"},
            {"label": "동작", "value": "더워요 요청 반영"},
            {"label": "상태", "value": "요청 반영"},
        ],
    }
    assert result["items"][1]["event_type"] == "automation_pause_reflected"
    assert result["items"][1]["action"] == "자동제어 중지 요청 반영"
    assert result["items"][1]["status"] == "reflected"


def test_recent_events_projects_acked_ir_command_with_temperature_as_applied_event():
    usecase = GetMobileRecentEventsUsecase(
        FakeRecentEventsRepository(
            [
                source(
                    source_type="device_commands",
                    source_id="command-1",
                    created_at=dt(13, 30),
                    command_type="IR_SEND",
                    command_status="ACKED",
                    command_source="AUTO",
                    decision_id="decision-1",
                    payload={"mode": "cool", "temp": 25, "raw": "hidden"},
                    location="1번 에어컨",
                )
            ]
        )
    )

    result = usecase.execute(current_session(), limit=20, cursor=None)

    assert result["items"][0] == {
        "id": "device_commands:command-1",
        "event_type": "automation_applied",
        "created_at": "2026-06-07T13:30:00+00:00",
        "location": "1번 에어컨",
        "action": "자동제어가 냉방 25도로 설정",
        "status": "applied",
        "title": "자동제어 설정이 적용됐습니다",
        "body": "자동제어가 냉방 온도를 25도로 설정했습니다.",
        "detail_rows": [
            {"label": "발생 시각", "value": "2026-06-07T13:30:00+00:00"},
            {"label": "대상", "value": "1번 에어컨"},
            {"label": "동작", "value": "냉방 설정"},
            {"label": "설정 온도", "value": "25도"},
            {"label": "상태", "value": "적용 완료"},
        ],
    }
    assert "payload" not in result["items"][0]
    assert "source_type" not in result["items"][0]
    assert "source_id" not in result["items"][0]


def test_recent_events_presents_dashboard_ir_commands_as_automation_adjustments():
    usecase = GetMobileRecentEventsUsecase(
        FakeRecentEventsRepository(
            [
                source(
                    source_type="device_commands",
                    source_id="manual-command-1",
                    created_at=dt(13, 45),
                    command_type="IR_SEND",
                    command_status="ACKED",
                    command_source="DASHBOARD",
                    decision_id=None,
                    payload={"mode": "cool", "temp": 24},
                    location="홀 에어컨",
                )
            ]
        )
    )

    result = usecase.execute(current_session(), limit=20, cursor=None)

    assert result["items"][0]["event_type"] == "automation_applied"
    assert result["items"][0]["action"] == "자동제어가 냉방 24도로 설정"
    assert result["items"][0]["title"] == "자동제어 설정이 적용됐습니다"
    assert result["items"][0]["body"] == "자동제어가 냉방 온도를 24도로 설정했습니다."


def test_recent_events_filters_internal_command_statuses():
    usecase = GetMobileRecentEventsUsecase(
        FakeRecentEventsRepository(
            [
                source(
                    source_type="device_commands",
                    source_id="pending",
                    command_status="PENDING",
                ),
                source(
                    source_type="device_commands",
                    source_id="sent",
                    command_status="SENT",
                ),
                source(
                    source_type="device_commands",
                    source_id="expired",
                    command_status="EXPIRED",
                ),
                source(
                    source_type="device_commands",
                    source_id="acked",
                    command_type="IR_SEND",
                    command_status="ACKED",
                    command_source="AUTO",
                    decision_id="decision-1",
                    payload={"mode": "cool", "temp": 25},
                ),
            ]
        )
    )

    result = usecase.execute(current_session(), limit=20, cursor=None)

    assert [item["id"] for item in result["items"]] == ["device_commands:acked"]


def test_recent_events_uses_cursor_pagination_with_stable_sort():
    same_time = dt(12)
    usecase = GetMobileRecentEventsUsecase(
        FakeRecentEventsRepository(
            [
                source(
                    source_type="comfort_feedback",
                    source_id="c",
                    created_at=same_time,
                    feedback_type="PAUSE_AUTOMATION",
                ),
                source(
                    source_type="comfort_feedback",
                    source_id="b",
                    created_at=same_time,
                    feedback_type="TOO_COLD",
                ),
                source(
                    source_type="comfort_feedback",
                    source_id="a",
                    created_at=same_time,
                    feedback_type="TOO_HOT",
                ),
            ]
        )
    )

    first_page = usecase.execute(current_session(), limit=2, cursor=None)
    second_page = usecase.execute(
        current_session(),
        limit=2,
        cursor=first_page["next_cursor"],
    )

    assert [item["id"] for item in first_page["items"]] == [
        "comfort_feedback:a",
        "comfort_feedback:b",
    ]
    assert [item["id"] for item in second_page["items"]] == [
        "comfort_feedback:c",
    ]
    assert second_page["next_cursor"] is None


def test_recent_events_cursor_uses_last_visible_event_when_filtered_rows_precede_it():
    same_time = dt(12)
    usecase = GetMobileRecentEventsUsecase(
        FakeRecentEventsRepository(
            [
                source(
                    source_type="comfort_feedback",
                    source_id="a-filtered",
                    created_at=same_time,
                    feedback_type="UNKNOWN",
                ),
                source(
                    source_type="comfort_feedback",
                    source_id="b-visible",
                    created_at=same_time,
                    feedback_type="TOO_HOT",
                ),
                source(
                    source_type="comfort_feedback",
                    source_id="c-visible",
                    created_at=same_time,
                    feedback_type="TOO_COLD",
                ),
            ]
        )
    )

    first_page = usecase.execute(current_session(), limit=1, cursor=None)
    second_page = usecase.execute(
        current_session(),
        limit=1,
        cursor=first_page["next_cursor"],
    )

    assert [item["id"] for item in first_page["items"]] == ["comfort_feedback:b-visible"]
    assert [item["id"] for item in second_page["items"]] == ["comfort_feedback:c-visible"]


def test_recent_events_rejects_invalid_cursor():
    usecase = GetMobileRecentEventsUsecase(FakeRecentEventsRepository([]))

    with pytest.raises(AppException) as exc_info:
        usecase.execute(current_session(), limit=20, cursor="not-a-server-cursor")

    assert exc_info.value.error_code == MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR
