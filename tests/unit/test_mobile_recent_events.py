from datetime import datetime, timezone

import pytest

from app.core.application.auth import MobileSession
from app.core.application.insights import GetMobileRecentEventsUsecase
from app.core.application.insights.get_mobile_recent_events_usecase import (
    DISPLAYABLE_COMMAND_STATUSES,
    RecentEventDetailRowResult,
    DISPLAYABLE_COMMAND_TYPES,
    FEEDBACK_PROJECTIONS,
)
from app.core.ports.contracts.store import RecentEventSourceView


class FakeRecentEventsRepository:
    """조회 포트 대역 — **SQL 이 지는 일을 실제로 흉내 낸다**(스코프·필터·정렬·페이지).

    ⚠️ 전 판본은 `store_id` 를 리스트에 담기만 하고 `self.sources` 를 통째로 돌려줬다.
    그래서 유즈케이스가 세션 대신 **아무 store_id 나 넘겨도 전 스위트가 초록**이었다
    (2026-08-03 뮤테이션 실측: `session.store_id` → 상수로 바꿔도 1542 passed).
    "남의 매장 이벤트가 새지 않도록" 이라는 주석이 붙은 한 줄인데 그물이 없었다.

    이제 행마다 `store_id` 를 갖고 대역이 직접 거른다 — 스코프가 틀리면 결과가 비고,
    필터·페이지네이션도 여기서 돌아 유즈케이스가 넘긴 값이 실제로 쓰이는지 재진다.
    """

    def __init__(self, sources: list[RecentEventSourceView], *, store_ids: list[str] | None = None):
        self.sources = sources
        # 행별 소속 매장. 안 주면 전부 현재 세션 매장 것으로 본다.
        self.store_ids = store_ids or [current_session().store_id] * len(sources)
        self.calls = []

    def list_recent_event_sources(
        self,
        *,
        store_id: str,
        command_statuses,
        command_types,
        feedback_types,
        limit: int,
        after,
    ) -> list[RecentEventSourceView]:
        self.calls.append(
            {
                "store_id": store_id,
                "command_statuses": tuple(command_statuses),
                "command_types": tuple(command_types),
                "feedback_types": tuple(feedback_types),
                "limit": limit,
                "after": after,
            }
        )
        scoped = [s for s, owner in zip(self.sources, self.store_ids) if owner == store_id]
        kept = [s for s in scoped if self._displayable(s, command_statuses, command_types, feedback_types)]
        # 어댑터 order_by 와 같은 순서: created_at DESC, 그 다음 (종류, id) ASC.
        # 어댑터 order_by 와 같은 순서: created_at DESC, 그 다음 (종류, id) ASC.
        kept.sort(key=lambda s: (s.source_type, s.source_id))
        kept.sort(key=lambda s: s.created_at, reverse=True)
        if after is not None:
            # 어댑터 keyset 과 같은 판정 — 혼합 방향이라 단일 튜플 비교로는 안 된다.
            at, st, sid = after
            kept = [
                s
                for s in kept
                if s.created_at < at or (s.created_at == at and (s.source_type, s.source_id) > (st, sid))
            ]
        return kept[:limit]

    @staticmethod
    def _displayable(s, command_statuses, command_types, feedback_types) -> bool:
        if s.source_type == "comfort_feedback":
            return s.feedback_type in feedback_types
        return s.command_status in command_statuses and s.command_type in command_types


def current_session() -> MobileSession:
    return MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )


def dt(hour: int, minute: int = 0) -> datetime:
    return datetime(2026, 6, 7, hour, minute, tzinfo=timezone.utc)


class _SourceRow(RecentEventSourceView):
    """대역 전용 행 — SQL 이 `WHERE` 로 거르는 값을 여기서 흉내 내려고 덧붙인다.

    프로덕션 `RecentEventSourceView` 에는 이 둘이 없다. 응용층이 안 읽어서 걷었고
    (2026-08-03), 거르기는 조회가 진다. 그런데도 대역이 이 값을 쥐는 이유는
    **유즈케이스가 필터 인자를 실제로 넘기는지**를 재기 위해서다 — 안 넘기면 대역이
    못 걸러 결과가 달라진다.
    """

    command_type: str | None = None
    command_status: str | None = None


def source(**overrides) -> _SourceRow:
    data = {
        "source_type": "comfort_feedback",
        "source_id": "018ff6f2-7b4a-7000-8d84-54c93f5b8a66",
        "created_at": dt(12),
        "feedback_type": "TOO_HOT",
    }
    data.update(overrides)
    return _SourceRow(**data)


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

    # `model_dump()` 로 비교한다 — wire 로 나가는 키 집합·값을 그대로 재는 자리다
    # (`success()` 가 이 모델을 `jsonable_encoder` 로 낮춰 그대로 내보낸다).
    assert result.items[0].model_dump() == {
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
    assert result.items[1].event_type == "automation_pause_reflected"
    assert result.items[1].action == "자동제어 중지 요청 반영"
    assert result.items[1].status == "reflected"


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
                    payload={"mode": 1, "temp": 25, "raw": "hidden"},  # mode 1 = COOL (펌웨어 계약 uint)
                    location="1번 에어컨",
                )
            ]
        )
    )

    result = usecase.execute(current_session(), limit=20, cursor=None)

    # `model_dump()` 로 비교한다 — wire 로 나가는 키 집합·값을 그대로 재는 자리다
    # (`success()` 가 이 모델을 `jsonable_encoder` 로 낮춰 그대로 내보낸다).
    assert result.items[0].model_dump() == {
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
    assert "payload" not in result.items[0]
    assert "source_type" not in result.items[0]
    assert "source_id" not in result.items[0]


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
                    payload={"mode": 1, "temp": 24},
                    location="홀 에어컨",
                )
            ]
        )
    )

    result = usecase.execute(current_session(), limit=20, cursor=None)

    assert result.items[0].event_type == "automation_applied"
    assert result.items[0].action == "자동제어가 냉방 24도로 설정"
    assert result.items[0].title == "자동제어 설정이 적용됐습니다"
    assert result.items[0].body == "자동제어가 냉방 온도를 24도로 설정했습니다."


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
                    payload={"mode": 1, "temp": 25},
                ),
            ]
        )
    )

    result = usecase.execute(current_session(), limit=20, cursor=None)

    assert [item.id for item in result.items] == ["device_commands:acked"]


def test_recent_events_pages_with_a_stable_tiebreak():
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
    second_page = usecase.execute(current_session(), limit=2, cursor=first_page.next_cursor)

    assert [item.id for item in first_page.items] == [
        "comfort_feedback:a",
        "comfort_feedback:b",
    ]
    assert [item.id for item in second_page.items] == [
        "comfort_feedback:c",
    ]


def test_filtered_rows_do_not_consume_page_slots():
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
    second_page = usecase.execute(current_session(), limit=1, cursor=first_page.next_cursor)

    assert [item.id for item in first_page.items] == ["comfort_feedback:b-visible"]
    assert [item.id for item in second_page.items] == ["comfort_feedback:c-visible"]


# ---------------------------------------------------------------------------
# 모드 라벨 — **실제 생산자를 태운다**
# ---------------------------------------------------------------------------
#
# 2026-08-03: 이 파일의 다른 케이스들은 `payload={"mode": "cool"}` 처럼 **소문자 문자열**을
# 대역에 먹였는데, 그 모양을 만드는 프로덕션 코드가 없다. 소문자 `"cool"` 생산자를 세면
# 둘뿐이고 둘 다 프로덕션이 아니다(레포 루트에서):
#     grep -rHn '"cool"' app/ --include=*.py
# 하나는 화면 라벨표 자신이고 하나는 `dev_seed.py` 다. 즉 **개발용 시드의 모양이 계약인 척
# 하며 화면 코드와 대역 양쪽에 박혀** 있었고, 그래서 라벨표를 통째로 무력화해도 전 스위트가
# 초록이었다.
#
# 그래서 여기서는 대역에 손으로 만든 dict 를 넣지 않고 **실제 생산자**
# (`Command.build_ir_command` — 수동 제어가 쓰는 유일한 팩토리)가 만든 payload 를 그대로
# 먹인다. 생산자 계약이 바뀌면 이 테스트가 먼저 빨개진다.
def _ir_payload(**kwargs) -> dict:
    from app.core.ports.contracts.command import Command

    return Command.build_ir_command("AA:BB:CC:DD:EE:FF", **kwargs).payload


def _one_command_event(payload: dict) -> dict:
    usecase = GetMobileRecentEventsUsecase(
        FakeRecentEventsRepository(
            [
                source(
                    source_type="device_commands",
                    source_id="cmd-1",
                    created_at=dt(13, 30),
                    command_type="IR_SEND",
                    command_status="ACKED",
                    payload=payload,
                    location="홀 에어컨",
                )
            ]
        )
    )
    result = usecase.execute(current_session(), limit=20, cursor=None)
    assert len(result.items) == 1
    return result.items[0]


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("COOL", "냉방"), ("HEAT", "난방"), ("DRY", "제습"), ("FAN", "송풍"), ("AUTO", "자동")],
)
def test_mode_label_reads_the_producers_uint_contract(mode, expected):
    """저장된 `mode` 는 펌웨어 계약상 uint 다 — 화면 라벨이 그 값을 읽어야 한다.

    전 판본은 소문자 문자열 키 표를 썼고 `isinstance(mode, str)` 이 아니면 기본값 '냉방' 을
    냈다. 실 payload 는 int 라 **모든 IR 명령이 '냉방'** 으로 나갔다(프로덕션 ACKED IR_SEND
    660건 중 43건이 이미 틀린 라벨이었다 — 2026-08-03 실측).
    """
    event = _one_command_event(_ir_payload(power=True, mode=mode, temp=24))

    assert event.action == f"자동제어가 {expected} 24도로 설정"


def test_power_off_does_not_borrow_the_mode_sentence():
    """전원 끄기는 `{"power": False}` 하나뿐이라 모드 문구를 빌리면 거짓말이 된다.

    구 판본은 `power` 를 아예 안 읽어 "자동제어가 냉방 설정을 적용했습니다" 를 냈다 —
    껐는데 켠 것처럼 보인다. 프로덕션에서 `mode` 키가 없는 37건 중 **33건이 이 모양**이다.
    """
    event = _one_command_event(_ir_payload(power=False))

    assert event.action == "자동제어가 전원을 끔"
    assert "냉방" not in event.body
    assert RecentEventDetailRowResult(label="동작", value="전원 끄기") in event.detail_rows


def test_scope_comes_from_the_session_not_from_anywhere_else():
    """남의 매장 이벤트가 새지 않는다 — 스코프는 세션이 정한다.

    ⚠️ 이 그물이 2026-08-03 까지 **없었다.** 유즈케이스의 `session.store_id` 를 상수로 바꾸는
    뮤테이션이 전 스위트를 통과했다(1542 passed). 대역이 `store_id` 를 리스트에 담기만 하고
    `sources` 를 통째로 돌려줬기 때문이다 — 인자만 받아쓰는 대역이 검사기의 사정거리를
    줄인 자리다(이 레포에서 세 번째 사례).

    그래서 여기서는 **다른 매장 행을 실제로 섞어 넣고** 결과에 안 나오는 것을 잰다.
    대역이 스코프로 거르므로, 유즈케이스가 세션 아닌 값을 넘기면 결과가 빈다.
    """
    other_store = "018ff6f2-7b4a-7000-8d84-54c93f5b8a99"
    mine = source(
        source_type="comfort_feedback", source_id="mine", created_at=dt(12), feedback_type="TOO_HOT"
    )
    theirs = source(
        source_type="comfort_feedback", source_id="theirs", created_at=dt(13), feedback_type="TOO_HOT"
    )
    repo = FakeRecentEventsRepository([mine, theirs], store_ids=[current_session().store_id, other_store])
    usecase = GetMobileRecentEventsUsecase(repo)

    result = usecase.execute(current_session(), limit=20, cursor=None)

    assert [item.id for item in result.items] == ["comfort_feedback:mine"]
    assert repo.calls[0]["store_id"] == current_session().store_id


def test_display_rules_reach_the_query_port():
    """표시 대상 판정은 유즈케이스가 쥐고 **조회 포트로 값이 건너간다**.

    이 어서션이 없으면 판정 상수를 안 넘기거나 빈 값을 넘겨도 아무도 모른다 — 그 순간
    거르기가 사라져 페이지가 표시 불가 행으로 채워진다(구 500 캡이 만든 문제와 같은 모양).
    """
    repo = FakeRecentEventsRepository([])
    GetMobileRecentEventsUsecase(repo).execute(current_session(), limit=7, cursor=None)

    call = repo.calls[0]
    assert call["command_statuses"] == DISPLAYABLE_COMMAND_STATUSES
    assert call["command_types"] == DISPLAYABLE_COMMAND_TYPES
    # 문구 테이블 키가 곧 표시 대상이다 — 목록을 손으로 두 벌 적지 않는다.
    assert call["feedback_types"] == tuple(FEEDBACK_PROJECTIONS)
    # limit+1 을 요청한다 — "다음 페이지가 있나" 를 여분 한 개로 판정하기 때문이다.
    assert (call["limit"], call["after"]) == (8, None)


@pytest.mark.parametrize(
    ("payload", "expected_action"),
    [
        ({"mode": True}, "자동제어가 설정 적용"),
        ({"temp": "abc"}, "자동제어가 설정 적용"),
        ({"mode": "cool", "temp": 24}, "자동제어가 24도로 설정"),
    ],
)
def test_broken_payload_does_not_crash_and_does_not_guess(payload, expected_action):
    """계약 밖 payload 는 500 이 아니라 '모드를 안 말하는 문장'이 된다.

    · `{"mode": True}` — 파이썬에서 `True` 는 `int` 라 안 거르면 1(냉방)로 읽힌다
    · `{"temp": "abc"}` — 전 판본은 `float(temp)` 를 그냥 불러 `ValueError` → 500 이었다
    · `{"mode": "cool"}` — dev seed 가 만들던 옛 모양. 이제 모드를 말하지 않는다
    """
    assert _one_command_event(payload).action == expected_action
