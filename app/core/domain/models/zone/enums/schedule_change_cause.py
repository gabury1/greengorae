"""시간표 전환점이 **왜** 바뀌었나를 가르는 어휘."""

from enum import StrEnum


class ScheduleChangeCause(StrEnum):
    # 손님이 덥다·춥다를 눌러 그 구간이 ±1℃ 밀렸다. 유지 시간 묶음에는 창 끝 복귀 좌표의 CREATED 행이
    # 하나 더 있고 그 before/after 는 누른 방향의 반대 한 걸음이다. 누른 줄은 묶음에서 좌표가 가장 이른 줄이다.
    FEEDBACK = "FEEDBACK"
    FEEDBACK_EXPAND = "FEEDBACK_EXPAND"  # 같은 값인 다른 구간까지 명시 승인으로 함께 밀렸다
    OPERATOR = "OPERATOR"  # 운영자가 편집 창구로 직접 고쳤다
    MIGRATION = "MIGRATION"  # 이관이 만든 초기 시간표 — 누른 사람이 없다
    OWNER = "OWNER"  # 점주가 앱 편집 창구로 직접 고쳤다
