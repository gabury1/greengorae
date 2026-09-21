"""domain · Enum — 규칙 판정의 상태 셋(S4)."""

from enum import StrEnum


class RuleJudgementState(StrEnum):
    FIRED = "FIRED"  # 조건 하나가 걸렸다
    IDLE = "IDLE"  # 어느 조건에도 안 걸렸다 — 직전 결정을 유지한다
    NO_READING = "NO_READING"  # 실온을 모른다
