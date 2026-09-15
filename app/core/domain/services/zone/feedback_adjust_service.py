"""손님이 누른 방향 버튼이 지금 구간의 설정 온도를 어느 쪽으로 얼마나 조정하는가.

버튼 하나가 시간표를 얼마나 옮기는지는 업무 규칙이지 조율이 아니다. 이 파일이 그 규칙을
소유하고, 유즈케이스는 여기서 나온 값을 받아 저장하기만 한다 — 조정 폭을 창구에 적으면
조정 경로가 늘 때마다(피드백 · 확장) 그 숫자가 채널 수만큼 갈린다.

- **범위를 재지 않는다.** 조정 후 값이 안전 범위 안인지는 `ZoneSchedule` 의 필드 검증이
  지고(그 모듈 docstring — 범위 상수의 유일한 소유자), 그것을 재는 자리는 창구다 —
  여기서 함께 재면 "조정 불가"와 "조정했더니 범위 밖"이 한 예외로 뭉쳐 채널이 어휘를
  못 고른다.

**조정 폭이 대칭이라 반대로 누르면 원위치다.** 그 대칭이 일일 상한을 뺀 근거의 한 축이라
(`feedback_guard_service` 의 NOTE), 한쪽 폭만 키우는 순간 그 근거가 사라진다.
"""

from app.core.domain.models.feedback.enums.feedback_type import FeedbackType

# 한 번 누를 때 옮기는 폭. 1℃ 인 근거는 되먹임이 아니라 사람 쪽이다 — 손님이 체감할 수 있는
# 가장 작은 폭이어야 "눌러도 아무 일이 없다" 와 "확 추워졌다" 사이에 선다. 이 값을
# 키우려면 쿨다운(`DEFAULT_FEEDBACK_COOLDOWN_SECONDS`)도 함께 봐야 한다: 폭이 커질수록
# 잘못 조정한 한 번의 대가가 커지고, 그 대가를 줄이는 것이 기다림이다.
FEEDBACK_STEP_C = 1

# 어휘 → 조정 방향. 어휘가 이미 방향이라 두 줄은 제 이름을 부호로 옮긴 것뿐이고, 그래도 표가
# 서 있는 이유는 **폭의 소유자가 한 곳이어야** 하기 때문이다 — 부르는 쪽이 부호를 직접
# 적으면 `FEEDBACK_STEP_C` 가 그 자리마다 복사된다.
_STEP_BY_TYPE = {
    FeedbackType.STEP_DOWN: -FEEDBACK_STEP_C,
    FeedbackType.STEP_UP: +FEEDBACK_STEP_C,
}


class FeedbackAdjustService:
    """방향 버튼이 지금 구간의 설정 온도를 어느 쪽으로 얼마나 조정하는가를 진다."""

    def adjusted_setpoint(self, current_setpoint_c: int, feedback_type: FeedbackType) -> int:
        """지금 값을 그 버튼이 가리키는 쪽으로 `FEEDBACK_STEP_C` 만큼 조정한 값.

        **끄기(`None`)를 받지 않는다** — 꺼진 구간에는 조정할 값이 없고, 그 판정은 여기 오기 전에
        창구가 진다(`zone_schedule_service.run_of` 가 낸 전환점의 `setpoint_c` 를 본다).

        Args:
            current_setpoint_c: 지금 구간의 설정 온도.
            feedback_type: 손님이 누른 버튼. 어휘의 모든 값이 방향이라 고를 것이 없다.
        Returns:
            조정 후 값. **안전 범위 밖일 수 있다** — 재는 자리는 여기가 아니다(모듈 docstring).
        """
        return current_setpoint_c + _STEP_BY_TYPE[feedback_type]
