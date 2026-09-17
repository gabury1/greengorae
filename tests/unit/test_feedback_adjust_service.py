"""domain/services/zone — 버튼 하나가 설정 온도를 **어느 쪽으로 얼마나** 조정하는가.

여기가 못박는 것은 둘이다.

1. **대칭이다** — 내리기와 올리기의 조정 폭이 크기가 같고 방향만 반대다. 그 대칭이 일일
   상한을 뺀 근거의 한 축이라(반대로 누르면 원위치), 한쪽만 커지는 순간 그 근거가 사라진다.
2. **범위를 안 잰다** — 조정 후 값이 18~30 밖일 수 있다. 재는 자리는 `ZoneSchedule`
   생성자(필드 검증)이고, 그 결과를 유즈케이스가 채널 어휘("이미 가장 낮습니다")로
   옮긴다.
"""

import pytest

from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.services.zone.feedback_adjust_service import (
    FEEDBACK_STEP_C,
    FeedbackAdjustService,
)


# 포트를 안 드는 판정이라 세우는 데 재료가 없고, 호출 사이에 남는 값도 없다 —
# 한 인스턴스를 파일 전체가 나눠 써도 답이 갈리지 않는다.
SERVICE = FeedbackAdjustService()


class TestAdjustedSetpoint:
    def test_내리기는_내린다(self):
        assert SERVICE.adjusted_setpoint(23, FeedbackType.STEP_DOWN) == 23 - FEEDBACK_STEP_C

    def test_올리기는_올린다(self):
        assert SERVICE.adjusted_setpoint(23, FeedbackType.STEP_UP) == 23 + FEEDBACK_STEP_C

    def test_반대로_누르면_원위치다(self):
        # 편집이 대칭이라는 사실 자체를 잰다 — 상한을 뺀 근거가 여기 걸려 있다.
        once = SERVICE.adjusted_setpoint(23, FeedbackType.STEP_DOWN)
        assert SERVICE.adjusted_setpoint(once, FeedbackType.STEP_UP) == 23

    @pytest.mark.parametrize(
        ("current_c", "feedback_type", "expected_c"),
        [(18, FeedbackType.STEP_DOWN, 17), (30, FeedbackType.STEP_UP, 31)],
    )
    def test_안전_범위_밖으로도_조정한다(self, current_c, feedback_type, expected_c):
        # 재는 자리가 여기가 아니다. 함께 재면 "조정할 수 없다" 와 "조정했더니 범위 밖" 이
        # 한 예외로 뭉쳐 채널이 어휘를 못 고른다.
        assert SERVICE.adjusted_setpoint(current_c, feedback_type) == expected_c

    @pytest.mark.parametrize("feedback_type", list(FeedbackType))
    def test_어휘의_모든_값이_조정_방향을_가진다(self, feedback_type):
        # 방향이 없는 값이 어휘에 들어오면 여기가 먼저 빨개진다 — 그날은 창구가 "조정하는
        # 값인가" 를 다시 물어야 한다는 신호다.
        assert SERVICE.adjusted_setpoint(23, feedback_type) != 23
