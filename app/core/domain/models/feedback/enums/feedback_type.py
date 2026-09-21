"""domain · Enum — 손님 쾌적도 반응."""

from enum import StrEnum


class FeedbackType(StrEnum):
    def __new__(cls, value: str, alias: str):
        """멤버를 `(저장값, 앱 표기)` 두 인자로 세운다.

        Args:
            value: 원장·DB CHECK 에 적히는 값. `str(...)`·비교·직렬화가 전부 이 값이다.
            alias: 모바일 앱이 요청 본문에 적어 보내는 말. **입력에서만 통한다** —
                밖으로 나갈 때는 `value` 가 나가므로 왕복이 대칭이 아니다.
        """
        member = str.__new__(cls, value)
        member._value_ = value
        member.alias = alias
        return member

    @classmethod
    def _missing_(cls, value: object) -> "FeedbackType | None":
        """저장값으로 못 찾으면 앱 표기로 한 번 더 찾는다 — pydantic 파싱이 이 훅을 탄다.

        그래서 채널 쪽에 변환기를 따로 두지 않아도 요청 본문이 이 어휘로 세워진다.
        못 찾으면 파이썬이 `ValueError` 를 내고, 요청 파싱 중이었다면 그것이 422 가 된다.
        """
        return next((member for member in cls if member.alias == value), None)

    STEP_DOWN = ("STEP_DOWN", "down")
    STEP_UP = ("STEP_UP", "up")
