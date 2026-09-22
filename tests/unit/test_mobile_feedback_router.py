"""`POST /api/v1/mobile/feedback` — 운영 경로가 실제로 무엇을 받고 무엇을 거부하나.

NOTE **거부 그물은 여기여야 한다.** 전 판본은 이것을 유즈케이스 단위에서 쟀는데, 그 입력을
`FeedbackRequest.model_construct(type="loud")` 로 DTO 검증을 **일부러 우회해** 만들었다 —
운영 경로가 만들 수 없는 값이라 그 그물은 실제 거부를 지키지 않았다(2026-08-03 실측:
DTO 화이트리스트를 통째로 걷어도 전 스위트가 초록이었다).
"""

from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.common.dependencies import get_create_feedback_usecase, get_current_session
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.core.application.feedback.create_feedback_usecase import FeedbackReceiptResult
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.feedback.enums import FeedbackType

FEEDBACK_ID = "019700aa-0000-7000-8000-000000000011"
CREATED_AT = "2026-06-07T12:00:00+00:00"
ZONE_ID = "019700aa-0000-7000-8000-000000000022"


class FakeCreateFeedbackUsecase:
    def __init__(self):
        self.calls = []

    def execute(
        self,
        session: MobileSession,
        feedback_type: FeedbackType,
        zone_id: UUID | None = None,
        hold_minutes: int | None = None,
    ) -> FeedbackReceiptResult:
        self.calls.append(
            {
                "session": session,
                "feedback_type": feedback_type,
                "zone_id": zone_id,
                "hold_minutes": hold_minutes,
            }
        )
        return FeedbackReceiptResult(feedback_id=FEEDBACK_ID, created_at=CREATED_AT)


def build_test_client(usecase: FakeCreateFeedbackUsecase) -> TestClient:
    app = FastAPI()
    app.include_router(api_v1_router)
    app.dependency_overrides[get_current_session] = lambda: MobileSession(
        member_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        store_id="018ff6f2-7b4a-7000-8d84-54c93f5b8a68",
        store_role="owner",
    )
    app.dependency_overrides[get_create_feedback_usecase] = lambda: usecase
    return TestClient(app)


@pytest.mark.parametrize(
    ("sent", "expected"),
    [
        ("down", FeedbackType.STEP_DOWN),
        ("up", FeedbackType.STEP_UP),
    ],
)
def test_app_wording_reaches_the_usecase_as_business_vocabulary(sent, expected):
    """앱이 보내는 말이 업무 어휘로 세워져 유즈케이스에 닿는다 — 두 버튼 전부."""
    usecase = FakeCreateFeedbackUsecase()

    response = build_test_client(usecase).post("/api/v1/mobile/feedback", json={"type": sent})

    assert response.status_code == 200
    assert usecase.calls[0]["feedback_type"] is expected


def test_endpoint_returns_the_success_envelope():
    """봉투와 접수증이 그대로 나간다 — 라우터가 다시 옮겨 담지 않는다."""
    response = build_test_client(FakeCreateFeedbackUsecase()).post(
        "/api/v1/mobile/feedback", json={"type": "down"}
    )

    assert response.json() == {
        "status": 200,
        # `schedule` 은 접수증의 칸이지 라우터가 채우는 값이 아니다 — 시간표를 건드릴
        # 경로가 아니면 `null` 이고, 그 판정은 전부 유즈케이스가 낸다.
        "data": {"feedback_id": FEEDBACK_ID, "created_at": CREATED_AT, "schedule": None},
        "message": None,
    }


@pytest.mark.parametrize(
    "sent",
    [
        "loud",
        "",
        "STEP_DOWN_PLEASE",
        "Down",
        None,
        1,
        # 물러난 표기와 물러난 저장값. 받는 길을 남기지 않기로 했으므로 여기 선다 —
        # 호환 경로가 다시 생기면 이 줄들이 먼저 빨개진다.
        "hot",
        "cold",
        "pause",
        "TOO_HOT",
        "TOO_COLD",
        "PAUSE_AUTOMATION",
    ],
)
def test_words_outside_the_vocabulary_are_refused_before_the_usecase(sent):
    """어휘 밖은 422 이고 유즈케이스는 **불리지도 않는다**.

    `"STEP_DOWN_PLEASE"` 가 여기 있는 이유: 저장값 표기와 비슷하다고 통과하지 않는다.
    """
    usecase = FakeCreateFeedbackUsecase()

    response = build_test_client(usecase).post("/api/v1/mobile/feedback", json={"type": sent})

    assert response.status_code == 422
    assert usecase.calls == []


def test_the_stored_word_is_also_accepted():
    """업무 어휘를 그대로 보내도 받는다 — 어휘와 wire 를 묶은 결과다(의도된 성질).

    묶기를 되돌리는 날 이 단언이 먼저 빨개진다. 그게 신호다.
    """
    usecase = FakeCreateFeedbackUsecase()

    response = build_test_client(usecase).post("/api/v1/mobile/feedback", json={"type": "STEP_DOWN"})

    assert response.status_code == 200
    assert usecase.calls[0]["feedback_type"] is FeedbackType.STEP_DOWN


def test_a_zone_is_optional_and_arrives_as_none_when_omitted():
    """`zone_id` 를 안 실어도 받는다 — 앱과 lockstep 이 아니다(미결 Q3).

    필수로 바뀌면 여기가 먼저 빨개진다. 그날 이후 구버전 앱의 피드백이 전부 422 가 되는
    변경이라, 그 신호가 이 자리에 있어야 한다.
    """
    usecase = FakeCreateFeedbackUsecase()

    response = build_test_client(usecase).post("/api/v1/mobile/feedback", json={"type": "down"})

    assert response.status_code == 200
    assert usecase.calls[0]["zone_id"] is None


def test_a_sent_zone_reaches_the_usecase_as_a_uuid():
    """실어 보낸 존은 문자열이 아니라 `UUID` 로 세워져 닿는다 — 채널이 앞에서 판다."""
    usecase = FakeCreateFeedbackUsecase()

    response = build_test_client(usecase).post(
        "/api/v1/mobile/feedback", json={"type": "down", "zone_id": ZONE_ID}
    )

    assert response.status_code == 200
    assert usecase.calls[0]["zone_id"] == UUID(ZONE_ID)


@pytest.mark.parametrize("sent", ["not-a-uuid", "", 1])
def test_a_malformed_zone_is_refused_before_the_usecase(sent):
    """uuid 가 아닌 존은 422 이고 유즈케이스는 **불리지도 않는다**.

    매장 경계 판정(남의 매장 존)은 여기가 아니라 유즈케이스 자리다 — 그 판정에 세션이
    필요한데 DTO 는 세션을 모른다. 여기서 거르는 것은 모양뿐이다.
    """
    usecase = FakeCreateFeedbackUsecase()

    response = build_test_client(usecase).post(
        "/api/v1/mobile/feedback", json={"type": "down", "zone_id": sent}
    )

    assert response.status_code == 422
    assert usecase.calls == []


def test_client_sensor_fields_are_refused():
    """앱이 센서 값을 실어 보내도 안 받는다 — 측정의 출처는 기기지 앱이 아니다."""
    usecase = FakeCreateFeedbackUsecase()

    response = build_test_client(usecase).post(
        "/api/v1/mobile/feedback", json={"type": "down", "temperature": 28.5}
    )

    assert response.status_code == 422
    assert usecase.calls == []


@pytest.mark.parametrize("sent", [5, 30, 120])
def test_a_hold_on_the_scale_reaches_the_usecase_as_is(sent):
    """5분 눈금의 유지 시간은 받아서 그대로 넘긴다."""
    usecase = FakeCreateFeedbackUsecase()

    response = build_test_client(usecase).post(
        "/api/v1/mobile/feedback", json={"type": "up", "zone_id": ZONE_ID, "hold_minutes": sent}
    )

    assert response.status_code == 200
    assert usecase.calls[0]["hold_minutes"] == sent


def test_a_hold_is_optional_and_arrives_as_none_when_omitted():
    """유지 시간을 안 보내는 구버전 앱도 받는다 — 그때는 그날 끝까지 조정하는 경로다."""
    usecase = FakeCreateFeedbackUsecase()

    response = build_test_client(usecase).post(
        "/api/v1/mobile/feedback", json={"type": "up", "zone_id": ZONE_ID}
    )

    assert response.status_code == 200
    assert usecase.calls[0]["hold_minutes"] is None


@pytest.mark.parametrize("sent", [0, 3, 7, 12, 33, 119, 125, -5])
def test_a_hold_off_the_scale_is_refused_before_the_usecase(sent):
    """5~120분, 5분 단위 밖은 422 이고 유즈케이스는 불리지도 않는다."""
    usecase = FakeCreateFeedbackUsecase()

    response = build_test_client(usecase).post(
        "/api/v1/mobile/feedback", json={"type": "up", "zone_id": ZONE_ID, "hold_minutes": sent}
    )

    assert response.status_code == 422
    assert usecase.calls == []
