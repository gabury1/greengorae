"""domain/services/zone — 버튼 하나가 설정 온도를 **어느 쪽으로 얼마나** 조정하는가.

여기가 못박는 것은 셋이다.

1. **대칭이다** — 덥다와 춥다의 조정 폭이 크기가 같고 방향만 반대다. 그 대칭이 일일 상한을
   뺀 근거의 한 축이라(반대로 누르면 원위치), 한쪽만 커지는 순간 그 근거가 사라진다.
2. **`PAUSE_AUTOMATION` 은 조정 어휘가 아니다** — 그 버튼은 온도를 조정하라는 말이 아니다.
   창구가 그 목록을 손으로 적지 않도록 판정을 여기서 낸다.
3. **범위를 안 잰다** — 조정 후 값이 18~30 밖일 수 있다. 재는 자리는
   `feedback_guard_service.ensure_within_hard_limit` 이고, 갈라야 채널이
   "이미 가장 낮습니다" 라는 어휘를 실을 수 있다.
"""

import pytest

from app.core.domain.models.feedback.enums import FeedbackType
from app.core.domain.services.zone.feedback_adjust_service import (
    FEEDBACK_STEP_C,
    is_temperature_complaint,
    adjusted_setpoint,
)


class TestIsTemperatureComplaint:
    @pytest.mark.parametrize("feedback_type", [FeedbackType.TOO_HOT, FeedbackType.TOO_COLD])
    def test_덥다와_춥다는_온도_조정_버튼이다(self, feedback_type):
        assert is_temperature_complaint(feedback_type) is True

    def test_자동제어_중지는_온도_조정_버튼이_아니다(self):
        assert is_temperature_complaint(FeedbackType.PAUSE_AUTOMATION) is False


class TestAdjustedSetpoint:
    def test_덥다는_내린다(self):
        assert adjusted_setpoint(23, FeedbackType.TOO_HOT) == 23 - FEEDBACK_STEP_C

    def test_춥다는_올린다(self):
        assert adjusted_setpoint(23, FeedbackType.TOO_COLD) == 23 + FEEDBACK_STEP_C

    def test_반대로_누르면_원위치다(self):
        # 걸음이 대칭이라는 사실 자체를 잰다 — 상한을 뺀 근거가 여기 걸려 있다.
        once = adjusted_setpoint(23, FeedbackType.TOO_HOT)
        assert adjusted_setpoint(once, FeedbackType.TOO_COLD) == 23

    @pytest.mark.parametrize(
        ("current_c", "feedback_type", "expected_c"),
        [(18, FeedbackType.TOO_HOT, 17), (30, FeedbackType.TOO_COLD, 31)],
    )
    def test_안전_범위_밖으로도_조정한다(self, current_c, feedback_type, expected_c):
        # 재는 자리가 여기가 아니다. 함께 재면 "조정할 수 없다" 와 "조정했더니 범위 밖" 이
        # 한 예외로 뭉쳐 채널이 어휘를 못 고른다.
        assert adjusted_setpoint(current_c, feedback_type) == expected_c

    def test_조정_어휘가_아니면_거절한다(self):
        with pytest.raises(ValueError):
            adjusted_setpoint(23, FeedbackType.PAUSE_AUTOMATION)
