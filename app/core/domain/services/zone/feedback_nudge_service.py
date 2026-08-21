"""손님의 *"덥다·춥다"* 가 지금 구간의 설정 온도를 어느 쪽으로 얼마나 미는가.

버튼 하나가 시간표를 얼마나 옮기는지는 업무 규칙이지 조율이 아니다. 이 파일이 그 규칙을
소유하고, 유즈케이스는 여기서 나온 값을 받아 앉히기만 한다 — 걸음 폭을 창구에 적으면 미는
경로가 늘 때마다(피드백 · 확장) 그 숫자가 채널 수만큼 갈린다.

- **주입받을 포트가 없어 모듈 함수로 둔다.** 포트를 받아야 하면 생성자가 필요해 클래스가 된다
  (`ZoneService`·`HubService`). ⚠️ 포트는 상태가 아니라 협력자다 — 도메인 서비스가 포트를
  받아 조회·저장을 하는 것은 정상이고, 금지되는 것은 **포트 말고 호출 간에 남는 값**이다
  (`feedback_guard_service`·`zone_schedule_service` 가 같은 문장을 적어 뒀다).
- **저장소를 안 만지고 시계를 안 부른다.** 지금 값과 어휘만 받는다.
- **범위를 재지 않는다.** 밀고 난 값이 안전 범위 안인지는 `feedback_guard_service.
  ensure_within_hard_limit` 이 지고, 그것을 부르는 자리는 창구다 — 여기서 함께 재면 *"밀 수
  없다"* 와 *"밀었더니 범위 밖"* 이 한 예외로 뭉쳐 채널이 어휘를 못 고른다.
- 실패는 `ValueError` 다 — `AppException` 을 던지지 않는다(근거의 정본은
  `domain/models/zone/schedule.py` 모듈 docstring).

**걸음이 대칭이라 반대로 누르면 원위치다.** 그 대칭이 일일 상한을 뺀 근거의 한 축이라
(`feedback_guard_service` 의 NOTE), 한쪽 걸음만 키우는 순간 그 근거가 사라진다.
"""

from app.core.domain.models.feedback.enums.feedback_type import FeedbackType

# 한 번 누를 때 옮기는 폭. 1℃ 인 근거는 되먹임이 아니라 사람 쪽이다 — 손님이 체감할 수 있는
# 가장 작은 걸음이어야 *"눌러도 아무 일이 없다"* 와 *"확 추워졌다"* 사이에 선다. 이 값을
# 키우려면 쿨다운(`DEFAULT_FEEDBACK_COOLDOWN_SECONDS`)도 함께 봐야 한다: 걸음이 커질수록
# 잘못 민 한 번의 대가가 커지고, 그 대가를 줄이는 것이 기다림이다.
FEEDBACK_STEP_C = 1

# 어휘 → 걸음 방향. `PAUSE_AUTOMATION` 이 여기 **없는 것이 판정**이다 — 그 버튼은 온도를
# 옮기라는 말이 아니라 자동제어를 놓으라는 말이라, 밀 방향 자체가 없다.
_STEP_BY_TYPE = {
    FeedbackType.TOO_HOT: -FEEDBACK_STEP_C,  # 덥다 → 낮춘다
    FeedbackType.TOO_COLD: +FEEDBACK_STEP_C,  # 춥다 → 올린다
}


def is_temperature_complaint(feedback_type: FeedbackType) -> bool:
    """이 버튼이 **시간표를 밀라는 말인가.**

    창구가 `feedback_type in (TOO_HOT, TOO_COLD)` 를 손으로 적지 않게 하는 자리다. 그 목록을
    창구에 적으면 어휘가 늘 때(앱에 버튼이 하나 더 생길 때) 어느 창구가 그것을 미는 축으로
    보는지가 파일마다 갈린다.

    Args:
        feedback_type: 손님이 누른 버튼의 업무 어휘.
    Returns:
        온도를 미는 버튼이면 True. `PAUSE_AUTOMATION` 은 False 다.
    """
    return feedback_type in _STEP_BY_TYPE


def nudged_setpoint(current_setpoint_c: int, feedback_type: FeedbackType) -> int:
    """지금 값을 그 버튼이 가리키는 쪽으로 한 걸음 민 값.

    **끄기(`None`)를 받지 않는다** — 꺼진 구간에는 밀 값이 없고, 그 판정은 여기 오기 전에
    창구가 진다(`zone_schedule_service.run_of` 가 낸 전환점의 `setpoint_c` 를 본다).

    Args:
        current_setpoint_c: 지금 구간의 설정 온도.
        feedback_type: 손님이 누른 버튼. 미는 버튼이어야 한다.
    Returns:
        밀고 난 값. **안전 범위 밖일 수 있다** — 재는 자리는 여기가 아니다(모듈 docstring).
    Raises:
        ValueError: 미는 버튼이 아니면(`PAUSE_AUTOMATION`).
    """
    step = _STEP_BY_TYPE.get(feedback_type)
    if step is None:
        raise ValueError(f"시간표를 미는 어휘가 아닙니다: {feedback_type}")
    return current_setpoint_c + step
