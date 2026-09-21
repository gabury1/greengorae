"""시간표 전환점이 **왜** 바뀌었나를 가르는 어휘."""

from enum import StrEnum


class ScheduleChangeCause(StrEnum):
    FEEDBACK = "FEEDBACK"  # 손님이 덥다·춥다를 눌러 그 구간이 ±1℃ 밀렸다
    FEEDBACK_EXPAND = "FEEDBACK_EXPAND"  # 같은 값인 다른 구간까지 명시 승인으로 함께 밀렸다
    OPERATOR = "OPERATOR"  # 운영자가 편집 창구로 직접 고쳤다
    MIGRATION = "MIGRATION"  # 이관이 만든 초기 시간표 — 누른 사람이 없다
    OWNER = "OWNER"  # 점주가 앱 편집 창구로 직접 고쳤다
