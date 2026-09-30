"""wire 스냅샷 — 시간표 전환점 종류 `MANUAL`(자동제어 중지)이 실제로 나가는 바이트.

이 종류가 응답에 실리는 자리 셋(시간표 조회 둘 · 존 목록)과 이 종류의 구간에서 나가는
거절 하나(피드백)를 박제한다. 기존 스냅샷은 덮지 않고 파일을 새로 더한다 — 그쪽 바이트가
바뀌면 이 종류를 모르는 앱 빌드의 계약이 깨진 것이다. 종류를 안 실은 `UPDATE` 의 거절
(`ZONE_SCHEDULE_KIND_REQUIRED`)은 이 종류의 이름을 모르는 일반 규칙이라 채널별 파일
(`test_wire_mobile.py` · `test_wire_dashboard.py`)에 있다.

`test_wire_inventory` 가 스냅샷 파일과 `assert_wire` 호출을 `test_wire_*.py` 전체에서
대조하므로, 이 파일의 이름도 그 모양을 따른다.
"""

from __future__ import annotations

from datetime import time
from decimal import Decimal

from app.common.dependencies import (
    get_create_feedback_usecase,
    get_mobile_list_zones_usecase,
    get_zone_schedule_usecase,
)
from app.common.error import AppException, ZoneErrorCode
from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.application.zone.result.zone_detail_result import ZoneResult
from app.core.application.zone.result.zone_schedule_result import (
    ZoneScheduleEntryResult,
    ZoneScheduleResult,
)
from app.core.application.zone.zone.list_zones_usecase import (
    ZoneListItemResult,
    ZoneListResult,
    ZoneModeBadgeResult,
)
from app.core.domain.models.device.enums.aircon_status import AirconStatus
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from tests.wire.conftest import (
    AIRCON_UUID,
    DT,
    DT2,
    STORE_ID,
    STORE_UUID,
    ZONE_ID,
    ZONE_UUID,
    assert_wire,
    stub,
)

MOBILE_SCHEDULE = f"/api/v1/mobile/zones/{ZONE_ID}/schedule"
DASHBOARD_SCHEDULE = f"/api/v1/dashboard/stores/{STORE_ID}/zones/{ZONE_ID}/schedule"

# 월요일 12:00~14:00 자동제어 중지 — 그 전환점은 온도도 규칙도 `null` 이고 종류만 다르다.
SCHEDULE_WITH_MANUAL = ZoneScheduleResult(
    zone_id=ZONE_UUID,
    entries=[
        ZoneScheduleEntryResult(
            iso_weekday=1, at=time(0, 0), kind=ScheduleKind.OFF, setpoint_c=None, memo=None
        ),
        ZoneScheduleEntryResult(
            iso_weekday=1, at=time(9, 0), kind=ScheduleKind.SETPOINT, setpoint_c=24, memo=None
        ),
        ZoneScheduleEntryResult(
            iso_weekday=1, at=time(12, 0), kind=ScheduleKind.MANUAL, setpoint_c=None, memo="점심 피크"
        ),
        ZoneScheduleEntryResult(
            iso_weekday=1, at=time(14, 0), kind=ScheduleKind.SETPOINT, setpoint_c=24, memo=None
        ),
    ],
)


def test_wire_mobile_get_zone_schedule_with_a_manual_switch(wire_app, client):
    stub(wire_app, get_zone_schedule_usecase, SCHEDULE_WITH_MANUAL)

    response = client.get(MOBILE_SCHEDULE)

    assert_wire("mobile_get_zone_schedule_with_manual", response)


def test_wire_dashboard_get_zone_schedule_with_a_manual_switch(wire_app, client):
    stub(wire_app, get_zone_schedule_usecase, SCHEDULE_WITH_MANUAL)

    response = client.get(DASHBOARD_SCHEDULE)

    assert_wire("dashboard_get_zone_schedule_with_manual", response)


def test_wire_mobile_list_zones_in_a_manual_run(wire_app, client):
    """그 구간의 존 한 줄 — `schedule_kind` 만 `"MANUAL"` 이고 `operation_mode.mode` 는 `"AUTO"` 다.

    두 칸은 철자가 같은 값을 쓰지만 서로를 안 바꾼다: 앞엣것은 시간표가 지금 어떤 구간인지,
    뒤엣것은 사장님이 그 존에 건 운영 모드다.
    """
    stub(
        wire_app,
        get_mobile_list_zones_usecase,
        ZoneListResult(
            items=[
                ZoneListItemResult(
                    zone=ZoneResult(
                        id=ZONE_UUID,
                        store_id=STORE_UUID,
                        name="주방",
                        status=ZoneStatus.ACTIVE,
                        created_at=DT,
                        updated_at=DT2,
                    ),
                    aircons=[
                        AirconDetailResult(
                            id=AIRCON_UUID,
                            store_id=STORE_UUID,
                            name="주방 에어컨",
                            brand="WINIA",
                            protocol="TCL112AC",
                            rated_kw=Decimal("2.5"),
                            install_location="주방",
                            status=AirconStatus.ACTIVE,
                            created_at=DT,
                            updated_at=DT2,
                        )
                    ],
                    operation_mode=ZoneModeBadgeResult(
                        mode=OperationMode.AUTO, effective_at=None, until=None
                    ),
                    temperature_c=25.5,
                    setpoint_c=None,
                    next_switch_at=time(14, 0),
                    next_schedule_kind=ScheduleKind.SETPOINT,
                    next_setpoint_c=24,
                    schedule_kind=ScheduleKind.MANUAL,
                    rule=None,
                    rule_status=None,
                )
            ],
            unassigned_aircon_count=0,
        ),
    )

    response = client.get("/api/v1/mobile/zones")

    assert_wire("mobile_list_zones_with_manual", response)
    body = response.json()["data"]["items"][0]
    assert (body["schedule_kind"], body["operation_mode"]["mode"]) == ("MANUAL", "AUTO")


def test_wire_mobile_feedback_refused_in_a_manual_run(wire_app, client):
    """그 구간의 누름은 접수증이 아니라 409 다 — `outcome` 에 새 값이 생기지 않는다."""
    stub(
        wire_app,
        get_create_feedback_usecase,
        raises=AppException(ZoneErrorCode.ZONE_SCHEDULE_MANUAL_RUN),
    )

    response = client.post("/api/v1/mobile/feedback", json={"type": "up", "zone_id": ZONE_ID})

    assert_wire("mobile_feedback_manual_run", response, status_code=409)
