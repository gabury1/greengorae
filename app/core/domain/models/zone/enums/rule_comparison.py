"""domain · Enum — 규칙 조건의 비교 방향."""

from enum import StrEnum


class RuleComparison(StrEnum):
    AT_LEAST = "AT_LEAST"  # 이 온도 이상이면
    AT_MOST = "AT_MOST"  # 이 온도 이하면
