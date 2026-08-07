"""domain · Enum — 손님 쾌적도 반응.

손님이 남긴 반응이 무엇인지를 가르는 어휘. `comfort_feedback.feedback_type` 컬럼이 담는
값의 정본이고, 저장·조회·모바일 요청 파싱이 이 타입 하나를 공용 계약으로 쓴다.

- 각 값은 손님이 누른 버튼 하나다: 덥다(TOO_HOT) · 춥다(TOO_COLD) · 자동제어 잠깐 멈춤
  (PAUSE_AUTOMATION).
- 값은 DB CHECK(`ck_comfort_feedback_feedback_type`)와 1:1이다 — 짝이라 함께 늘린다.
- 멤버마다 **모바일 앱이 그것을 적어 보내는 말**을 함께 든다(두 번째 인자). 그래서 종류를
  늘리면 그 표기도 같은 줄에서 정해진다 — 따로 둔 사전은 빠뜨릴 수 있지만 인자는 못 빠뜨린다.
- NOTE **도메인이 채널 표기를 아는 것은 대가를 치른 선택이다.** 별칭을 usecase 의 매핑
  dict 로 내리면 어휘와 나란히 손봐야 하는 짝이 하나 더 생긴다. 어휘를 늘린다는 것은 앱에
  버튼을 늘린다는 뜻이라 둘이 어차피 같이 움직인다. 앱이 보내면 안 될 종류가 생기는 날에는
  `_missing_` 을 걷고 채널 쪽에 화이트리스트를 세워라 — 그때는 목록이 두 벌이 되는 값을 치른다.
"""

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

    TOO_HOT = ("TOO_HOT", "hot")
    TOO_COLD = ("TOO_COLD", "cold")
    PAUSE_AUTOMATION = ("PAUSE_AUTOMATION", "pause")
