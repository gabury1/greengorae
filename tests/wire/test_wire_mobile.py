"""mobile_router 13개 엔드포인트의 wire 스냅샷.

mobile은 13개 전부 `response_model=SuccessResponse[...]`가 선언돼 있지만, 라우터가
success()로 JSONResponse를 직접 돌려주므로 그 스키마는 런타임에 돌지 않는다.
그래서 /home과 /recent-events처럼 유스케이스가 **dict를 그대로 흘려보내는** 엔드포인트는
DTO(MobileHomeResponse 등)가 아니라 dict의 키 순서가 그대로 wire에 나간다.

그 사실이 /zones 의 스냅샷을 특별하게 만든다 — `response_model` 이 필터가 아니므로
`protocol` 이 빠지는 것을 증명하는 것은 타입 선언이 아니라 이 바이트뿐이다.

NOTE 2026-08-24 9 → 8: 되돌리기(`POST /mobile/schedule-changes/{group_id}/revert`)를
    제품에서 뺐다. 스냅샷 파일(`mobile_revert_schedule_change.json`)도 함께 지웠다.
NOTE 2026-08-25 8 → 9: 존 목록(`GET /mobile/zones`)을 냈다. 앱이 `zone_id` 를 얻는
    유일한 길이다(TG-265 1C-M, 슬라이스 S1).
NOTE 2026-09-15 9 → 11: 점주 앱 시간표 창구 둘(`GET`·`PATCH /mobile/zones/{zone_id}/schedule`)을
    열었다(§A).
NOTE 2026-09-15 11 → 12: 통계 탭 실측 시계열(`GET /mobile/zones/{zone_id}/readings`)을
    열었다(§C-뒤 C5).
NOTE 2026-09-15 12 → 13: 통계 탭 설정 이력(`GET /mobile/zones/{zone_id}/setpoint-history`)을
    열었다(§C-뒤 C6).
"""

from __future__ import annotations

from datetime import datetime, time, timezone
from decimal import Decimal
from uuid import UUID

from app.common.dependencies import (
    get_create_feedback_usecase,
    get_expand_feedback_usecase,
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
from app.common.clock import KST
from app.common.error import AppException, MobileErrorCode, ZoneErrorCode
from app.core.application.feedback.create_feedback_usecase import (
    FeedbackReceiptResult,
    ScheduleAdjustResult,
)
from app.core.application.insights import GetRecentEventsUsecase
from app.core.application.store import GetStoreSettingsUsecase
from app.core.application.store.settings.result.business_hours_result import BusinessHoursResult
from app.core.domain.models.store.values.business_hours import BusinessHours
from app.core.application.store.settings.result.temperature_range_result import (
    TemperatureRangeResult,
)
from app.core.application.store.settings.update_store_business_hours_usecase import (
    BusinessHoursUpdateResult,
)
from app.core.application.store.settings.update_store_temperature_range_usecase import (
    TemperatureRangeUpdateResult,
)
from app.core.application.zone.readings.get_zone_readings_usecase import (
    ReadingInterval,
    ZoneReadingSampleResult,
    ZoneReadingSeriesResult,
)
from app.core.application.zone.schedule.get_zone_setpoint_history_usecase import (
    ZoneSetpointHistoryResult,
    ZoneSetpointStepResult,
)
from app.core.application.zone.result.zone_detail_result import ZoneResult
from app.core.application.zone.schedule.expand_feedback_usecase import FeedbackExpandResult
from app.core.application.zone.result.zone_schedule_result import (
    ZoneScheduleEntryResult,
    ZoneScheduleResult,
)
from app.core.application.zone.mode.set_zone_operation_mode_usecase import ZoneOperationModeResult
from app.core.application.zone.zone.list_zones_usecase import (
    ZoneListItemResult,
    ZoneListResult,
    ZoneModeBadgeResult,
)
from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.domain.models.control.values.temperature_range import TemperatureRange
from app.core.domain.models.device.enums.aircon_status import AirconStatus
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.rule_action import RuleAction
from app.core.domain.models.zone.enums.rule_comparison import RuleComparison
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.values.rule import RuleCondition, ZoneScheduleRule
from app.core.domain.models.zone.values.rule_judgement import RuleJudgement
from app.core.domain.models.zone.enums.rule_judgement_state import RuleJudgementState
from app.core.ports.contracts.command import Command
from app.core.ports.contracts.store import RecentEventSourceView, StoreSettingsView

from tests.wire.conftest import (
    AIRCON_UUID,
    DT,
    DT2,
    DT2_ISO,
    DT_ISO,
    STORE_ID,
    STORE_UUID,
    ZONE_ID,
    ZONE_UUID,
    assert_wire,
    bind,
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
            "automation": {"status": "running", "label": "자동제어 중"},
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
            "aircons": [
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
    # 조정까지 간 누름을 싣는다 — 이 엔드포인트의 계약은 `schedule` 봉투가 지고, 그 안의
    # 세 요약(`effective_until`·`interrupted_by_off_run`·`stopped_by_rule`)으로 화면이
    # 문장을 고른다.
    stub(
        wire_app,
        get_create_feedback_usecase,
        FeedbackReceiptResult(
            feedback_id=str(AIRCON_UUID),
            created_at=DT.isoformat(),
            schedule=ScheduleAdjustResult(
                outcome="APPLIED",
                zone_id=ZONE_UUID,
                setpoint_c=25,
                group_id=ZONE_UUID,
                effective_until=time(20, 0),
                interrupted_by_off_run=True,
                stopped_by_rule=False,
            ),
        ),
    )

    response = client.post("/api/v1/mobile/feedback", json={"type": "up"})

    # NOTE 유즈케이스 Result 가 그대로 나간다 — `success()` 가 JSONResponse 를 직접 돌려주므로
    # 라우터의 `response_model` 은 명세용이지 필터가 아니다. 좁히는 책임은 Result 에 있다.
    assert_wire("mobile_feedback", response)


def test_wire_mobile_feedback_rule_run(wire_app, client):
    """`outcome:"RULE_RUN"` 의 와이어 모양 — 기존 스냅샷(`mobile_feedback`)은 `APPLIED`
    뿐이라, 규칙 구간에서 누른 접수증(문서 §2 #4)이 실제로 어떤 바이트로 나가는지가 한 번도
    안 잡혀 있었다. 기존 스냅샷은 덮지 않고 케이스를 하나 더한다(`mobile_get_zone_schedule_
    with_a_rule` 과 같은 방식)."""
    stub(
        wire_app,
        get_create_feedback_usecase,
        FeedbackReceiptResult(
            feedback_id=str(AIRCON_UUID),
            created_at=DT.isoformat(),
            schedule=ScheduleAdjustResult(
                outcome="RULE_RUN",
                zone_id=ZONE_UUID,
            ),
        ),
    )

    response = client.post("/api/v1/mobile/feedback", json={"type": "up"})

    assert_wire("mobile_feedback_rule_run", response)


class _FakeRecentEventSources:
    """조회 포트 대역 — **행만 준다.** 표시 대상 판정·스코프는 여기서 안 흉내 낸다.

    그 충실도는 `tests/unit/test_mobile_recent_events.py` 의 대역이 잰다. 여기서 재는 것은
    투영 이후 **바이트**라, 대역이 필터를 흉내 내면 스냅샷이 대역 로직에 매달릴 뿐이다.
    대신 받은 인자는 기록해 둔다 — 라우터가 기본 `limit`/`cursor` 를 넘기는지가 이 경로에서
    실제로 도는지 함께 보기 위해서다.
    """

    def __init__(self, sources):
        self.sources = sources
        self.calls: list[dict] = []

    def list_recent_event_sources(self, **kwargs):
        self.calls.append(kwargs)
        # keyset 은 흉내 안 낸다 — 그 충실도는 유닛·통합 대역이 잰다. 여기서 재는 것은
        # 라우터→유즈케이스→포트로 인자가 건너가고 응답 바이트가 계약대로 나오는지다.
        return self.sources[: kwargs["limit"]]


def test_wire_mobile_recent_events(wire_app, client):
    """**실제 유즈케이스**를 태운 wire 스냅샷.

    NOTE 2026-08-03 까지 이 자리는 유즈케이스를 통째로 stub 하고 손으로 만든 dict 를
    스냅샷했다. 그 dict 는 실제 출력과 네 군데가 달랐다(`24℃` vs `24도` · `자동제어 적용` vs
    `자동제어 설정이 적용됐습니다` · `reflected` vs `applied` · `detail_rows` 첫 칸의
    `발생 시각` 누락). 즉 이 엔드포인트의 wire 계약을 재는 유일한 테스트가 투영 로직을 한 줄도
    안 태웠고, 스냅샷 자체가 **틀린 계약을 자신 있게 문서화**하고 있었다.

    IR payload 를 손으로 안 적고 실 생산자(`Command.build_ir_command`)에서 받는 것도 같은
    이유다 — 저장되는 `mode` 는 펌웨어 uint 라, 손으로 적으면 그 순간 계약과 갈린다.

    NOTE **`mode` 는 `COOL` 이면 안 된다.** 구 버그의 기본값이 '냉방' 이라, 냉방으로 스냅샷을
    뜨면 라벨표를 통째로 무력화해도 바이트가 그대로다(2026-08-03 뮤테이션으로 실증 —
    `COOL` 로 잡았더니 wire 78건이 전부 초록이었다). 기본값과 안 겹치는 모드를 골라야 이
    스냅샷이 모드 매핑을 실제로 잰다.
    """
    ir_payload = Command.build_ir_command("AA:BB:CC:DD:EE:FF", power=True, mode="HEAT", temp=26).payload
    sources = _FakeRecentEventSources(
        [
            RecentEventSourceView(
                source_type="comfort_feedback",
                source_id="019700aa-0000-7000-8000-0000000000e2",
                created_at=DT2,
                feedback_type="STEP_DOWN",
            ),
            RecentEventSourceView(
                source_type="device_commands",
                source_id="019700aa-0000-7000-8000-0000000000e1",
                created_at=DT,
                payload=ir_payload,
                location="1층 홀",
            ),
        ]
    )
    bind(
        wire_app,
        get_recent_events_usecase,
        GetRecentEventsUsecase(sources),
    )

    response = client.get("/api/v1/mobile/recent-events")

    assert_wire("mobile_recent_events", response)
    # 라우터의 기본 페이지가 유즈케이스를 거쳐 포트까지 값으로 닿는다.
    # limit+1 — "다음 페이지가 있나" 를 여분 한 개로 판정한다.
    assert (sources.calls[0]["limit"], sources.calls[0]["after"]) == (21, None)
    assert sources.calls[0]["store_id"] == STORE_ID


class _FakeStoreSettingsQueries:
    """조회 포트 대역 — 설정 투영 하나만 준다."""

    def __init__(self, settings: StoreSettingsView):
        self.settings = settings

    def get_settings(self, store_id: str) -> StoreSettingsView:
        return self.settings


def test_wire_mobile_settings(wire_app, client):
    """**실제 유즈케이스**를 태운 wire 스냅샷 — 포트가 건넨 값객체가 응답 모양으로 옮겨지는 길까지 잰다.

    대역 유즈케이스가 투영을 그대로 돌려주면, 값객체의 필드 순서가 응답 바이트에 새는 것을
    못 잡는다(값객체와 응답의 날짜 예외 필드 순서가 다르다).
    """
    bind(
        wire_app,
        get_mobile_settings_usecase,
        GetStoreSettingsUsecase(
            _FakeStoreSettingsQueries(
                StoreSettingsView(
                    temperature_range=TemperatureRange(min_c=22.0, max_c=26.0),
                    business_hours=BusinessHours.model_validate({"weekly": WEEKLY, "overrides": OVERRIDES}),
                )
            )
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
        TemperatureRangeUpdateResult(temperature_range=TemperatureRangeResult(min_c=23.0, max_c=27.0)),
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
        BusinessHoursUpdateResult(
            business_hours=BusinessHoursResult.of(
                BusinessHours.model_validate({"weekly": WEEKLY, "overrides": OVERRIDES})
            )
        ),
    )

    response = client.put(
        "/api/v1/mobile/settings/business-hours",
        json={"weekly": WEEKLY, "overrides": [{"date": "2026-07-15", "closed": True, "reason": "정기휴무"}]},
    )

    assert_wire("mobile_update_business_hours", response)


# 존 목록은 앱이 `zone_id` 를 얻는 유일한 길이다. 이 스냅샷의 계약은 여섯이다:
# 존 한 줄이 `zone` 봉투 없이 펴져 나가는 것 · 에어컨이 `id`·`name` 둘만 드는 것 ·
# `protocol`(IR 프로토콜 이름)이 **어디에도 없는** 것(D13) · 존 대표 온도 `temperature_c`
# 가 이 갈래에만 실리는 것(대시보드 목록에는 그 칸이 없다) · 지금 설정값과 다음 전환 시각
# 두 칸이 **비어 있어도 키로 남는 것**(생략되면 앱이 두 부재를 못 가른다) · 그리고 구역
# 미배정 대수가 존 줄이 아니라 **봉투**에 한 칸으로 붙는 것.


def test_wire_mobile_list_zones(wire_app, client):
    # 유즈케이스는 채널을 모르는 한 벌을 낸다 — `protocol` 이 실린 그것을 그대로 먹여야
    # 접히는 것이 실제로 접히는지 잰다. 대역이 미리 좁힌 것을 먹이면 아무것도 안 재는
    # 스냅샷이 된다.
    usecase = stub(
        wire_app,
        get_mobile_list_zones_usecase,
        ZoneListResult(
            items=[
                ZoneListItemResult(
                    zone=ZoneResult(
                        id=ZONE_UUID,
                        store_id=STORE_UUID,
                        name="라운지",
                        status=ZoneStatus.ACTIVE,
                        created_at=DT,
                        updated_at=DT2,
                    ),
                    aircons=[
                        AirconDetailResult(
                            id=AIRCON_UUID,
                            store_id=STORE_UUID,
                            name="홀 에어컨",
                            brand="WINIA",
                            protocol="TCL112AC",
                            rated_kw=Decimal("2.5"),
                            install_location="1층 홀",
                            status=AirconStatus.ACTIVE,
                            created_at=DT,
                            updated_at=DT2,
                        )
                    ],
                    operation_mode=ZoneModeBadgeResult(mode=OperationMode.MANUAL, effective_at=DT, until=DT2),
                    temperature_c=24.5,
                    setpoint_c=26,
                    next_switch_at=time(22, 0),
                    # 다음 구간 두 칸도 `null` 이 아닌 값을 먹인다 — 정수가 와이어에 실리는 모양을 잰다.
                    next_schedule_kind=ScheduleKind.SETPOINT,
                    next_setpoint_c=24,
                    # 기본값(`OFF`)이 아닌 값을 먹인다 — 그래야 이 칸이 실제로 접혀 나오는지
                    # 못 잰다는 사고를 피한다(`unassigned_aircon_count` 와 같은 근거).
                    schedule_kind=ScheduleKind.SETPOINT,
                )
            ],
            # 0 이 아닌 값을 먹인다 — 기본값 그대로면 이 칸이 실제로 접혀 나오는지 못 잰다.
            unassigned_aircon_count=2,
        ),
    )

    response = client.get("/api/v1/mobile/zones")

    assert_wire("mobile_list_zones", response)
    # 스냅샷이 통째로 다시 떠지는 사고에도 이 한 줄은 남는다 — 설치·운영자 관심사가
    # 점주 앱 계약으로 새는 것을 이름으로 막는다.
    assert "protocol" not in response.text
    # 매장 경계는 세션이 진다 — 경로에 매장이 없고, 라우터가 세션의 매장을 접어 넘긴다.
    assert usecase.calls[0][1]["store_id"] == STORE_UUID


def test_wire_mobile_list_zones_with_a_rule(wire_app, client):
    """`rule`·`rule_status` 가 `null` 이 아니라 실제 값으로 나가는 자리 — 기존 스냅샷은
    전부 `"rule":null,"rule_status":null` 이라, 앱이 실제로 파싱할 `rule_status:
    {state, rule_id, setpoint_c}` 객체의 와이어 모양이 한 번도 안 잡혀 있었다. 기존
    스냅샷은 덮지 않고 케이스를 하나 더한다(`mobile_get_zone_schedule_with_a_rule` 과
    같은 방식)."""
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
                    next_switch_at=time(9, 0),
                    next_schedule_kind=ScheduleKind.OFF,
                    schedule_kind=ScheduleKind.RULE,
                    rule=ZoneScheduleRule(
                        rules=[
                            RuleCondition(
                                id="high-temp",
                                comparison=RuleComparison.AT_LEAST,
                                threshold_c=25,
                                action=RuleAction.SETPOINT,
                                setpoint_c=23,
                            ),
                            RuleCondition(
                                id="low-temp",
                                comparison=RuleComparison.AT_MOST,
                                threshold_c=22,
                                action=RuleAction.SETPOINT,
                                setpoint_c=26,
                            ),
                        ]
                    ),
                    rule_status=RuleJudgement(
                        state=RuleJudgementState.FIRED, rule_id="high-temp", setpoint_c=23
                    ),
                )
            ],
            unassigned_aircon_count=0,
        ),
    )

    response = client.get("/api/v1/mobile/zones")

    assert_wire("mobile_list_zones_with_rule", response)


# 모드 전환은 존 자원 아래 한 자리다. 이 스냅샷의 계약은 `mode` 가 어휘 글자꼴 그대로
# (`"MANUAL"`) 나가는 것과, 복귀 예약이 없을 때 `until` 이 필드 생략이 아니라 `null` 이라는
# 것이다 — *"해제할 때까지"* 를 화면이 그 `null` 로 읽는다.


def test_wire_mobile_set_zone_operation_mode(wire_app, client):
    stub(
        wire_app,
        get_set_zone_operation_mode_usecase,
        ZoneOperationModeResult(zone_id=ZONE_UUID, mode=OperationMode.MANUAL, until=DT2),
    )

    response = client.post(
        f"/api/v1/mobile/zones/{ZONE_ID}/operation-mode",
        json={"mode": "MANUAL", "until": DT2_ISO},
    )

    assert_wire("mobile_set_zone_operation_mode", response)


def test_wire_mobile_get_zone_schedule(wire_app, client):
    stub(
        wire_app,
        get_zone_schedule_usecase,
        ZoneScheduleResult(
            zone_id=ZONE_UUID,
            entries=[
                ZoneScheduleEntryResult(
                    iso_weekday=1,
                    at=time(7, 0),
                    kind=ScheduleKind.SETPOINT,
                    setpoint_c=23,
                    memo="점심 손님 몰릴 때라 1도 낮춤",
                ),
                ZoneScheduleEntryResult(
                    iso_weekday=1, at=time(20, 0), kind=ScheduleKind.OFF, setpoint_c=None, memo=None
                ),
            ],
        ),
    )

    response = client.get(f"/api/v1/mobile/zones/{ZONE_ID}/schedule")

    assert_wire("mobile_get_zone_schedule", response)


def test_wire_mobile_get_zone_schedule_with_a_rule(wire_app, client):
    """`rule` 이 `null` 이 아니라 실제 값으로 나가는 자리 — 기존 스냅샷은 전부
    `"rule": null` 이라, 여기서 조건 목록이 그대로 실리는 것을 새 스냅샷으로 잡아 둔다
    (기존 스냅샷은 덮지 않고 케이스를 하나 더한다)."""
    stub(
        wire_app,
        get_zone_schedule_usecase,
        ZoneScheduleResult(
            zone_id=ZONE_UUID,
            entries=[
                ZoneScheduleEntryResult(
                    iso_weekday=1,
                    at=time(13, 0),
                    kind=ScheduleKind.RULE,
                    setpoint_c=None,
                    rule=ZoneScheduleRule(
                        rules=[
                            RuleCondition(
                                id="hot",
                                comparison=RuleComparison.AT_LEAST,
                                threshold_c=28,
                                action=RuleAction.SETPOINT,
                                setpoint_c=24,
                            ),
                            RuleCondition(
                                id="cool-enough",
                                comparison=RuleComparison.AT_MOST,
                                threshold_c=26,
                                action=RuleAction.OFF,
                                setpoint_c=None,
                            ),
                        ]
                    ),
                    memo=None,
                ),
            ],
        ),
    )

    response = client.get(f"/api/v1/mobile/zones/{ZONE_ID}/schedule")

    assert_wire("mobile_get_zone_schedule_with_rule", response)


def test_wire_mobile_save_zone_schedule(wire_app, client):
    """편집 셋(세우기·옮기기·지우기)이 한 요청으로 간다 — 그래도 응답은 시간표 전량이다."""
    stub(
        wire_app,
        get_save_zone_schedule_usecase,
        ZoneScheduleResult(
            zone_id=ZONE_UUID,
            entries=[
                ZoneScheduleEntryResult(
                    iso_weekday=1,
                    at=time(7, 0),
                    kind=ScheduleKind.SETPOINT,
                    setpoint_c=23,
                    memo="점심 손님 몰릴 때라 1도 낮춤",
                ),
                ZoneScheduleEntryResult(
                    iso_weekday=1, at=time(15, 50), kind=ScheduleKind.SETPOINT, setpoint_c=24, memo=None
                ),
            ],
        ),
    )

    response = client.patch(
        f"/api/v1/mobile/zones/{ZONE_ID}/schedule",
        json={
            "ops": [
                {
                    "op": "CREATE",
                    "iso_weekday": 1,
                    "at": "07:00",
                    "setpoint_c": 23,
                    "memo": "점심 손님 몰릴 때라 1도 낮춤",
                },
                {"op": "UPDATE", "iso_weekday": 1, "at": "16:00", "to_at": "15:50", "setpoint_c": 24},
                {"op": "DELETE", "iso_weekday": 1, "at": "20:00"},
            ]
        },
    )

    assert_wire("mobile_save_zone_schedule", response)


# 통계 탭 그래프. 이 스냅샷의 계약은 셋이다: 온도와 습도가 **한 표본 안에** 나란히 실리는
# 것(칩 전환에 왕복이 없다는 합의가 이 바이트다) · 잰 값이 없는 눈금이 **빠지지 않고** 두
# 칸 `null` 로 남는 것(빠지면 화면이 시간축을 못 세운다) · 그리고 눈금이 봉투에 되돌아
# 실리는 것(표본이 시작 시각만 들어서 간격을 아는 자리가 봉투뿐이다).


def test_wire_mobile_zone_readings(wire_app, client):
    stub(
        wire_app,
        get_zone_readings_usecase,
        ZoneReadingSeriesResult(
            zone_id=ZONE_UUID,
            interval=ReadingInterval.MINUTES_30,
            samples=[
                ZoneReadingSampleResult(
                    at=datetime(2026, 7, 1, 12, 0, tzinfo=timezone.utc),
                    temperature_c=24.5,
                    humidity_percent=51.0,
                ),
                # 잰 값이 없는 눈금. 배열에서 빠지지 않는 것이 이 줄의 계약이다.
                ZoneReadingSampleResult(
                    at=datetime(2026, 7, 1, 12, 30, tzinfo=timezone.utc),
                    temperature_c=None,
                    humidity_percent=None,
                ),
                # 습도만 빈 눈금 — 온도가 있어도 습도는 빌 수 있다(저장부터 nullable).
                ZoneReadingSampleResult(
                    at=datetime(2026, 7, 1, 13, 0, tzinfo=timezone.utc),
                    temperature_c=25.0,
                    humidity_percent=None,
                ),
            ],
        ),
    )

    response = client.get(
        f"/api/v1/mobile/zones/{ZONE_ID}/readings",
        params={
            "from": "2026-07-01T12:00:00+00:00",
            "to": "2026-07-01T13:30:00+00:00",
            "interval": "30m",
        },
    )

    assert_wire("mobile_zone_readings", response)


# 계단 오버레이. 이 스냅샷의 계약은 셋이다: 첫 칸의 시각이 **창의 시작**이라는 것(창 안에
# 전환점이 없어도 그 칸이 선다) · 끄기 전환점이 `setpoint_c: null` 로 실린다는 것 · 시각이
# 매장 벽시계(KST)라 오프셋 `+09:00` 을 달고 나간다는 것. 실측 표본이 UTC 눈금으로 나가는
# 것과 표기가 갈리지만 같은 시간축 위의 순간이다.


def test_wire_mobile_zone_setpoint_history(wire_app, client):
    stub(
        wire_app,
        get_zone_setpoint_history_usecase,
        ZoneSetpointHistoryResult(
            zone_id=ZONE_UUID,
            steps=[
                # 창의 시작. 전환점이 아니라 그 순간을 지배하던 값이다.
                ZoneSetpointStepResult(at=datetime(2026, 8, 24, 12, 0, tzinfo=KST), setpoint_c=23),
                # 끄기 — 값이 `null` 인 칸이고, 화면이 그 구간을 안 그린다.
                ZoneSetpointStepResult(at=datetime(2026, 8, 24, 14, 30, tzinfo=KST), setpoint_c=None),
                ZoneSetpointStepResult(at=datetime(2026, 8, 24, 16, 0, tzinfo=KST), setpoint_c=25),
            ],
        ),
    )

    response = client.get(
        f"/api/v1/mobile/zones/{ZONE_ID}/setpoint-history",
        params={"from": "2026-08-24T12:00:00+09:00", "to": "2026-08-24T18:00:00+09:00"},
    )

    assert_wire("mobile_zone_setpoint_history", response)


GROUP_ID = "019700aa-0000-7000-8000-000000000051"
GROUP_UUID = UUID(GROUP_ID)
FEEDBACK_ID = "019700aa-0000-7000-8000-000000000053"


def test_wire_mobile_expand_feedback(wire_app, client):
    stub(
        wire_app,
        get_expand_feedback_usecase,
        FeedbackExpandResult(
            zone_id=ZONE_UUID,
            group_id=GROUP_UUID,
            setpoint_c=24,
            entries=[
                ZoneScheduleEntryResult(
                    iso_weekday=2, at=time(7, 0), kind=ScheduleKind.SETPOINT, setpoint_c=24, memo=None
                ),
                ZoneScheduleEntryResult(
                    iso_weekday=3, at=time(7, 0), kind=ScheduleKind.SETPOINT, setpoint_c=24, memo=None
                ),
            ],
        ),
    )

    response = client.post(
        f"/api/v1/mobile/feedback/{FEEDBACK_ID}/expand",
        json={"group_id": GROUP_ID},
    )

    assert_wire("mobile_expand_feedback", response)


# ── 에러 응답 ────────────────────────────────────────────────────────────────


def test_wire_mobile_settings_not_found_error(wire_app, client):
    stub(
        wire_app,
        get_mobile_settings_usecase,
        raises=AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND),
    )

    response = client.get("/api/v1/mobile/settings")

    assert_wire("mobile_settings_not_found", response, status_code=404)


def test_wire_mobile_save_zone_schedule_kind_required_error(wire_app, client):
    """종류를 안 실은 `UPDATE` 가 값 모양에서 추론할 수 없는 종류의 전환점을 가리켰을 때의 409."""
    stub(
        wire_app,
        get_save_zone_schedule_usecase,
        raises=AppException(
            ZoneErrorCode.ZONE_SCHEDULE_KIND_REQUIRED,
            detail="1요일 12:00:00: 이 전환점은 종류를 함께 보내야 고칠 수 있습니다",
        ),
    )

    response = client.patch(
        f"/api/v1/mobile/zones/{ZONE_ID}/schedule",
        json={"ops": [{"op": "UPDATE", "iso_weekday": 1, "at": "12:00"}]},
    )

    assert_wire("mobile_save_zone_schedule_kind_required", response, status_code=409)
