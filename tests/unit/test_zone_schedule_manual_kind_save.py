"""시간표 전환점 종류 `MANUAL`(자동제어 중지)의 저장 — 편집 요청이 `kind` 로 이 종류를 말한다.

`MANUAL` 은 끄기(`OFF`)와 값 모양이 같아 값에서는 추론되지 않는다. 그래서 세우는 길은
`kind="MANUAL"` 하나이고, 종류를 안 실은 편집이 이 전환점을 고치려 하면 거절된다(추론하면
끄기가 되어 그 시간대에 끄기 명령이 나간다). 그 거절 규칙 자체는 이 종류의 이름을 모르는
일반 규칙이라 `test_zone_schedule_usecases.py` 가 재고, 여기서는 이 종류에서 실제로 그렇게
되는지만 잰다.

대역(`world`)과 헬퍼는 저장 창구의 테스트 파일에서 빌린다. 같은 종류의 나머지 자리(발사기·
피드백·존 목록)는 `test_zone_schedule_manual_kind.py` 에 있다 — 그 파일이 다른 `world` 를
빌려 쓰고 있어 파일을 갈랐다.
"""

from datetime import time

import pytest
from pydantic import ValidationError

from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.schedule.save_zone_schedule_usecase import ScheduleOpKind, ZoneScheduleOp
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import DAY_START, ZoneSchedule
from tests.unit import test_zone_schedule_usecases as save_bench

# 저장 창구 대역의 세상을 빌린다 — 픽스처는 이 모듈의 이름으로 보여야 pytest 가 찾는다.
world = save_bench.world
store_id = save_bench.store_id

MON = save_bench.MON
NOON = time(12, 0)


def _op(op: ScheduleOpKind, at: time, **fields) -> ZoneScheduleOp:
    return ZoneScheduleOp(op=op, iso_weekday=MON, at=at, **fields)


def _manual_op(op: ScheduleOpKind, at: time, **fields) -> ZoneScheduleOp:
    return _op(op, at, kind=ScheduleKind.MANUAL, **fields)


def _rows(world) -> list[tuple]:
    return [(row.at, row.kind, row.setpoint_c, row.memo) for row in save_bench._stored(world)]


# ---------------------------------------------------------------------------
# 세우기·고치기
# ---------------------------------------------------------------------------


def test_종류를_실은_CREATE가_그_종류로_선다(world, store_id):
    result = save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.CREATE, NOON, memo="점심 피크")])

    assert _rows(world) == [(NOON, ScheduleKind.MANUAL, None, "점심 피크")]
    entry = result.entries[0]
    assert (entry.kind, entry.setpoint_c, entry.rule, entry.memo) == (
        ScheduleKind.MANUAL,
        None,
        None,
        "점심 피크",
    )


def test_구간을_세우는_편집_둘이_한_요청으로_선다(world, store_id):
    # 12:00~14:00 중지 — 끝점에 이전 값을 복원하는 전환점을 같이 세운다.
    save_bench._save(
        world,
        store_id,
        [
            _op(ScheduleOpKind.CREATE, time(9, 0), kind="SETPOINT", setpoint_c=24),
            _manual_op(ScheduleOpKind.CREATE, NOON),
            _op(ScheduleOpKind.CREATE, time(14, 0), kind="SETPOINT", setpoint_c=24),
        ],
    )

    assert [(at, kind) for at, kind, _, _ in _rows(world)] == [
        (time(9, 0), ScheduleKind.SETPOINT),
        (NOON, ScheduleKind.MANUAL),
        (time(14, 0), ScheduleKind.SETPOINT),
    ]


def test_UPDATE가_온도_전환점을_그_종류로_바꾼다(world, store_id):
    save_bench._save(world, store_id, [save_bench._create(MON, NOON, 24, memo="점심")])

    save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.UPDATE, NOON, memo="점심 피크")])

    assert _rows(world) == [(NOON, ScheduleKind.MANUAL, None, "점심 피크")]


def test_UPDATE가_자정_전환점을_그_종류로_바꾼다(world, store_id):
    # 자정을 넘기는 중지는 다음 요일의 00:00 을 고쳐서 만든다 — 그 칸은 지울 수도 새로 세울
    # 수도 없다.
    save_bench._save(world, store_id, [save_bench._create(MON, DAY_START, None)])

    save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.UPDATE, DAY_START)])

    assert _rows(world) == [(DAY_START, ScheduleKind.MANUAL, None, None)]


def test_자정_칸에_그_종류를_새로_세우면_충돌이다(world, store_id):
    save_bench._save(world, store_id, [save_bench._create(MON, DAY_START, None)])

    with pytest.raises(AppException) as raised:
        save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.CREATE, DAY_START)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE


def test_종류를_실은_UPDATE가_그_전환점을_온도로_되돌린다(world, store_id):
    save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.CREATE, NOON)])

    save_bench._save(world, store_id, [_op(ScheduleOpKind.UPDATE, NOON, kind="SETPOINT", setpoint_c=24)])

    assert _rows(world) == [(NOON, ScheduleKind.SETPOINT, 24, None)]


def test_종류를_실은_UPDATE가_그_전환점을_끄기로_바꾼다(world, store_id):
    save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.CREATE, NOON)])

    save_bench._save(world, store_id, [_op(ScheduleOpKind.UPDATE, NOON, kind="OFF")])

    assert _rows(world) == [(NOON, ScheduleKind.OFF, None, None)]


def test_종류를_실은_UPDATE가_그_전환점의_시각을_옮긴다(world, store_id):
    save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.CREATE, NOON, memo="점심 피크")])

    save_bench._save(
        world, store_id, [_manual_op(ScheduleOpKind.UPDATE, NOON, to_at=time(11, 30), memo="점심 피크")]
    )

    assert _rows(world) == [(time(11, 30), ScheduleKind.MANUAL, None, "점심 피크")]


# ---------------------------------------------------------------------------
# 모양 — 이 종류는 온도도 규칙도 싣지 않는다
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("values", [{"setpoint_c": 24}, {"rule": save_bench._RULE_BODY}])
@pytest.mark.parametrize("op", [ScheduleOpKind.CREATE, ScheduleOpKind.UPDATE])
def test_그_종류에_값을_실으면_편집을_세우지_못한다(op, values):
    with pytest.raises(ValidationError, match="종류"):
        _manual_op(op, NOON, **values)


def test_DELETE_편집에는_그_종류도_싣지_않는다():
    with pytest.raises(ValidationError, match="DELETE"):
        _manual_op(ScheduleOpKind.DELETE, NOON)


def test_종류를_안_실은_빈_편집은_끄기다(world, store_id):
    # 값이 비어 있다고 자동제어 중지가 되는 길은 없다.
    save_bench._save(world, store_id, [_op(ScheduleOpKind.CREATE, NOON)])

    assert _rows(world) == [(NOON, ScheduleKind.OFF, None, None)]


# ---------------------------------------------------------------------------
# 종류를 안 실은 편집은 이 전환점을 고치지 못한다
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "fields",
    [
        {"memo": "메모만 고친다"},
        {"to_at": time(11, 30)},
        {},
        {"setpoint_c": 25},
        {"rule": save_bench._RULE_BODY},
    ],
    ids=["메모만", "시각만", "빈_값", "온도를_실음", "규칙을_실음"],
)
def test_종류_없는_UPDATE는_409이고_그_전환점이_그대로다(world, store_id, fields):
    save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.CREATE, NOON, memo="점심 피크")])
    before = save_bench._stored(world)
    before_changes = len(save_bench._changes(world))

    with pytest.raises(AppException) as raised:
        save_bench._save(world, store_id, [_op(ScheduleOpKind.UPDATE, NOON, **fields)])

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_KIND_REQUIRED
    assert raised.value.status == 409
    # 끄기로 바뀌지 않았다 — 바뀌면 이 시간대에 끄기 명령이 나간다.
    assert save_bench._stored(world) == before
    assert before[0].kind is ScheduleKind.MANUAL
    assert len(save_bench._changes(world)) == before_changes


def test_종류_없는_UPDATE가_거절되면_같은_요청의_앞선_편집도_되감긴다(world, store_id):
    save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.CREATE, NOON)])
    before = save_bench._stored(world)

    with pytest.raises(AppException) as raised:
        save_bench._save(
            world,
            store_id,
            [save_bench._create(MON, time(9, 0), 24), _op(ScheduleOpKind.UPDATE, NOON, memo="메모")],
        )

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_KIND_REQUIRED
    assert world["unit_of_work"].rolled_back == 1
    assert save_bench._stored(world) == before


def test_종류_없는_DELETE는_그_전환점을_지운다(world, store_id):
    save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.CREATE, NOON)])

    save_bench._save(world, store_id, [save_bench._delete(MON, NOON)])

    assert _rows(world) == []


def test_점주_편집도_같은_규칙이다(world, store_id):
    save_bench._save(
        world, store_id, [_manual_op(ScheduleOpKind.CREATE, NOON)], cause=ScheduleChangeCause.OWNER
    )

    with pytest.raises(AppException) as raised:
        save_bench._save(world, store_id, [_op(ScheduleOpKind.UPDATE, NOON)], cause=ScheduleChangeCause.OWNER)

    assert raised.value.error_code is ZoneErrorCode.ZONE_SCHEDULE_KIND_REQUIRED


def test_추론할_수_있는_종류에_이_종류는_없다():
    assert ScheduleKind.MANUAL not in ZoneSchedule.INFERABLE_KINDS


# ---------------------------------------------------------------------------
# 라우터 관통 — 200 · 400 · 409
# ---------------------------------------------------------------------------


def _mobile(world, store_id):
    client = save_bench._mobile_client(world, save_bench._owner_of(store_id))
    return client, f"/api/v1/mobile/zones/{world['zone_id']}/schedule"


def _dashboard(world, store_id):
    client = save_bench._wired_client(world)
    return client, f"/api/v1/dashboard/stores/{store_id}/zones/{world['zone_id']}/schedule"


@pytest.mark.parametrize("channel", [_mobile, _dashboard], ids=["모바일", "대시보드"])
def test_라우터가_그_종류의_편집을_받고_조회가_그대로_낸다(world, store_id, channel):
    client, path = channel(world, store_id)

    saved = client.patch(
        path,
        json={
            "ops": [
                {"op": "CREATE", "iso_weekday": MON, "at": "12:00", "kind": "MANUAL", "memo": "점심 피크"},
                {"op": "CREATE", "iso_weekday": MON, "at": "14:00", "kind": "SETPOINT", "setpoint_c": 24},
            ]
        },
    )
    assert saved.status_code == 200, saved.text[:200]

    read = client.get(path)
    assert read.status_code == 200, read.text[:200]
    for body in (saved.json(), read.json()):
        assert body["data"]["entries"] == [
            {
                "iso_weekday": MON,
                "at": "12:00:00",
                "kind": "MANUAL",
                "setpoint_c": None,
                "rule": None,
                "memo": "점심 피크",
            },
            {
                "iso_weekday": MON,
                "at": "14:00:00",
                "kind": "SETPOINT",
                "setpoint_c": 24,
                "rule": None,
                "memo": None,
            },
        ]


@pytest.mark.parametrize("channel", [_mobile, _dashboard], ids=["모바일", "대시보드"])
def test_라우터가_그_종류에_값을_실은_편집을_400으로_막는다(world, store_id, channel):
    client, path = channel(world, store_id)

    response = client.patch(
        path,
        json={
            "ops": [{"op": "CREATE", "iso_weekday": MON, "at": "12:00", "kind": "MANUAL", "setpoint_c": 24}]
        },
    )

    assert response.status_code == 400, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_OP_SHAPE_INVALID"
    assert save_bench._stored(world) == []
    assert save_bench._changes(world) == []


@pytest.mark.parametrize("channel", [_mobile, _dashboard], ids=["모바일", "대시보드"])
def test_라우터가_종류_없는_UPDATE를_409로_막는다(world, store_id, channel):
    save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.CREATE, NOON)])
    before = save_bench._stored(world)
    client, path = channel(world, store_id)

    # `kind` 를 모르는 앱 빌드가 보내는 끄기 편집과 같은 모양이다.
    response = client.patch(path, json={"ops": [{"op": "UPDATE", "iso_weekday": MON, "at": "12:00"}]})

    assert response.status_code == 409, response.text[:200]
    assert response.json()["code"] == "ZONE_SCHEDULE_KIND_REQUIRED"
    assert save_bench._stored(world) == before


@pytest.mark.parametrize("channel", [_mobile, _dashboard], ids=["모바일", "대시보드"])
def test_라우터가_종류를_실은_UPDATE로_그_전환점을_되돌린다(world, store_id, channel):
    save_bench._save(world, store_id, [_manual_op(ScheduleOpKind.CREATE, NOON)])
    client, path = channel(world, store_id)

    response = client.patch(
        path,
        json={
            "ops": [{"op": "UPDATE", "iso_weekday": MON, "at": "12:00", "kind": "SETPOINT", "setpoint_c": 24}]
        },
    )

    assert response.status_code == 200, response.text[:200]
    assert _rows(world) == [(NOON, ScheduleKind.SETPOINT, 24, None)]
