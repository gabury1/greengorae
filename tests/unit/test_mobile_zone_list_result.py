"""점주 앱 존 목록이 대시보드 모양에서 무엇을 떨구는지 재는 그물.

`GET /mobile/zones` 와 `GET /dashboard/stores/{store_id}/zones` 는 **같은 유즈케이스**를
쓴다. 그래서 나가는 모양이 갈리는 유일한 자리가 `MobileZoneListResult.of` 이고, 그 접힘이
사라지면 IR 프로토콜 이름 같은 설치·운영자 값이 점주 앱 계약으로 조용히 새어 나간다.

wire 스냅샷(`tests/wire/test_wire_mobile.py::test_wire_mobile_list_zones`)이 바이트를 재고,
여기서는 접힘의 갈래 — 빈 목록 · 배정 0대 · 접힌 존 — 를 잰다.
"""

from datetime import datetime, time, timezone
from decimal import Decimal
from uuid import UUID

import pytest
from pydantic import ValidationError

from app.core.application.device.result.aircon_detail_result import AirconDetailResult
from app.core.application.zone.result.zone_detail_result import ZoneResult
from app.core.application.zone.zone.list_zones_usecase import (
    MobileZoneListResult,
    ZoneListItemResult,
    ZoneListResult,
    ZoneModeBadgeResult,
)
from app.core.domain.models.device.enums.aircon_status import AirconStatus
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.enums.zone_status import ZoneStatus

STORE_ID = UUID("019700aa-0000-7000-8000-000000000001")
ZONE_ID = UUID("019700aa-0000-7000-8000-000000000041")
AIRCON_ID = UUID("019700aa-0000-7000-8000-000000000011")
NOW = datetime(2026, 7, 1, 12, 0, 0, tzinfo=timezone.utc)


def _aircon(name: str = "홀 에어컨") -> AirconDetailResult:
    """대시보드가 받는 에어컨 한 대 — 설치·운영자 값이 전부 실려 있다."""
    return AirconDetailResult(
        id=AIRCON_ID,
        store_id=STORE_ID,
        name=name,
        brand="WINIA",
        protocol="TCL112AC",
        rated_kw=Decimal("2.5"),
        install_location="1층 홀",
        status=AirconStatus.ACTIVE,
        created_at=NOW,
        updated_at=NOW,
    )


def _item(*, status: ZoneStatus = ZoneStatus.ACTIVE, aircons=None) -> ZoneListItemResult:
    return ZoneListItemResult(
        zone=ZoneResult(
            id=ZONE_ID,
            store_id=STORE_ID,
            name="라운지",
            status=status,
            created_at=NOW,
            updated_at=NOW,
        ),
        aircons=[] if aircons is None else aircons,
        operation_mode=ZoneModeBadgeResult(mode=OperationMode.AUTO),
    )


def test_에어컨에서_id와_이름만_남긴다():
    result = MobileZoneListResult.of(ZoneListResult(items=[_item(aircons=[_aircon()])]))

    assert result.items[0].aircons[0].model_dump() == {"id": AIRCON_ID, "name": "홀 에어컨"}


def test_프로토콜이_어디에도_없다():
    # 설치·운영자 관심사다. 점주 앱에 읽는 화면이 없고, 한번 나가면 되무를 수 없다.
    dumped = MobileZoneListResult.of(ZoneListResult(items=[_item(aircons=[_aircon()])])).model_dump()

    assert "protocol" not in repr(dumped)


def test_존이_봉투_없이_펴져_나간다():
    # 대시보드는 `{"zone": {...}}` 로 한 겹 싼다. 앱이 `zone_id` 를 꺼내는 길을 짧게 둔다.
    item = MobileZoneListResult.of(ZoneListResult(items=[_item()])).items[0]

    assert (item.id, item.name) == (ZONE_ID, "라운지")


def test_매장과_시각을_안_싣는다():
    # 매장은 세션이 이미 정하고, 생성·수정 시각은 앱에 읽는 화면이 없다.
    keys = set(MobileZoneListResult.of(ZoneListResult(items=[_item()])).items[0].model_dump().keys())

    assert keys == {
        "id",
        "name",
        "status",
        "aircons",
        "operation_mode",
        "temperature_c",
        "setpoint_c",
        "next_switch_at",
        "next_schedule_kind",
        "next_setpoint_c",
        "schedule_kind",
        "rule",
        "rule_status",
    }


def test_다음_구간의_종류와_온도를_앱에_옮긴다():
    # 대시보드 한 줄에서는 직렬화에서 빠진 칸이라 속성으로 읽어 옮겨야 앱에 닿는다.
    item = _item().model_copy(
        update={
            "next_switch_at": time(15, 0),
            "next_schedule_kind": ScheduleKind.SETPOINT,
            "next_setpoint_c": 24,
        }
    )

    folded = MobileZoneListResult.of(ZoneListResult(items=[item])).items[0]

    assert (folded.next_switch_at, folded.next_schedule_kind, folded.next_setpoint_c) == (
        time(15, 0),
        ScheduleKind.SETPOINT,
        24,
    )


def test_다음_구간이_규칙이면_종류만_실리고_온도는_null이다():
    item = _item().model_copy(update={"next_switch_at": time(15, 0), "next_schedule_kind": ScheduleKind.RULE})

    dumped = MobileZoneListResult.of(ZoneListResult(items=[item])).items[0].model_dump(mode="json")

    assert (dumped["next_schedule_kind"], dumped["next_setpoint_c"]) == ("RULE", None)


def test_배정_0대인_존도_한_줄이다():
    # 존을 먼저 만들고 에어컨을 나중에 배정하는 것이 실제 순서다 — 빈 존이 정상 상태다.
    result = MobileZoneListResult.of(ZoneListResult(items=[_item(aircons=[])]))

    assert result.items[0].aircons == []


def test_접힌_존도_함께_나간다():
    # 거르는 축을 안 연다. 읽는 쪽이 빼려면 이 `status` 로 판정한다.
    result = MobileZoneListResult.of(ZoneListResult(items=[_item(status=ZoneStatus.INACTIVE)]))

    assert result.items[0].status is ZoneStatus.INACTIVE


def test_존이_없는_매장은_빈_목록이다():
    # 예외가 아니라 정상이다 — 유즈케이스가 그렇게 답하고, 접힘도 그 답을 지운다.
    assert MobileZoneListResult.of(ZoneListResult(items=[])).items == []


def test_미배정_대수가_봉투에_그대로_실린다():
    # 존 줄이 아니라 목록 전체에 하나 붙는 값이다 — 접히면서 떨어지면 앱이 그 줄을 못 그린다.
    folded = MobileZoneListResult.of(ZoneListResult(items=[], unassigned_aircon_count=3))

    assert folded.unassigned_aircon_count == 3


def test_모드_배지는_대시보드와_같은_모양을_쓴다():
    # 이미 얇고(모드·시작·복귀 셋) 두 채널이 같은 배지를 그린다 — 두 벌로 가르지 않는다.
    badge = MobileZoneListResult.of(ZoneListResult(items=[_item()])).items[0].operation_mode

    assert badge == ZoneModeBadgeResult(mode=OperationMode.AUTO)


def test_바꿀_수_없다():
    result = MobileZoneListResult.of(ZoneListResult(items=[_item()]))

    with pytest.raises(ValidationError):
        result.items = []
