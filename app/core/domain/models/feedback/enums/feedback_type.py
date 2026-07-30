"""쾌적도 피드백 종류 enum.

협력자: 순수 데이터 값객체. 저장·조회·모바일 요청 매핑이 이 타입을 공용 계약으로 소비한다.
"""

from enum import StrEnum


class FeedbackType(StrEnum):
    """손님이 남기는 쾌적도 반응. 값은 DB CHECK(`ck_comfort_feedback_feedback_type`)와 1:1.

    전에는 이 어휘가 usecase 의 `FEEDBACK_TYPE_BY_REQUEST_TYPE` dict 값(raw str)과
    DB CHECK 둘로 갈려 있었다 — 한쪽만 고치면 같은 값이 앱에서는 통과하고 DB 에서는
    거부되는 자리가 생긴다.
    """

    TOO_HOT = "TOO_HOT"
    TOO_COLD = "TOO_COLD"
    PAUSE_AUTOMATION = "PAUSE_AUTOMATION"
