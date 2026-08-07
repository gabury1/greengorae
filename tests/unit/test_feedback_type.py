"""`FeedbackType` — 저장값과 앱 별칭이 짝을 이룬다.

NOTE 2026-08-03 실측: 이 어휘의 별칭 세 칸 중 `hot`·`cold` 두 칸은 **서로 뒤집어도 전 스위트가
초록**이었다(당시엔 usecase 의 매핑 dict 였다). `pause` 한 칸만 덮여 있었고, 그 탓에 손님이
"더워요"를 눌러도 원장에 `TOO_COLD` 가 적히는 고장을 아무도 못 잡았다.

그래서 여기서는 **세 칸을 전부** 잰다. 한 칸만 재면 나머지 두 칸은 없는 그물이다.
"""

import pytest

from app.core.domain.models.feedback.enums import FeedbackType


@pytest.mark.parametrize(
    ("alias", "expected"),
    [
        ("hot", FeedbackType.TOO_HOT),
        ("cold", FeedbackType.TOO_COLD),
        ("pause", FeedbackType.PAUSE_AUTOMATION),
    ],
)
def test_app_alias_builds_the_business_vocabulary(alias, expected):
    """앱이 적어 보내는 말이 업무 어휘로 세워진다."""
    assert FeedbackType(alias) is expected


def test_every_member_carries_an_alias():
    """어휘를 늘리면서 별칭을 빼먹을 수 없다 — 인자라 생성 자체가 안 된다.

    이 단언이 지키는 것은 값이 아니라 **그 성질**이다. 별칭이 따로 있는 사전이었다면
    한쪽만 늘어나는 날이 오지만, 인자면 그 날이 오지 않는다.
    """
    assert [member.alias for member in FeedbackType] == ["hot", "cold", "pause"]


@pytest.mark.parametrize("member", list(FeedbackType))
def test_stored_value_is_the_business_word_not_the_alias(member):
    """원장·비교·직렬화에는 업무 어휘가 쓰인다 — 별칭이 저장으로 새면 DB CHECK 가 거부한다."""
    assert member.value == member.name
    assert str(member) == member.name
    assert member.alias != member.value


def test_alias_works_on_the_way_in_only():
    """별칭은 입력 관용이다. 나갈 때는 업무 어휘가 나가므로 왕복이 대칭이 아니다.

    이 비대칭을 모르고 `FeedbackType(x).value` 로 앱에 되돌려주면 앱이 못 알아본다.
    """
    assert FeedbackType("hot") is FeedbackType.TOO_HOT
    assert FeedbackType.TOO_HOT.value == "TOO_HOT"


@pytest.mark.parametrize("unknown", ["loud", "", "TOO_WARM", "Hot", "HOT"])
def test_unknown_words_are_refused(unknown):
    """어휘 밖은 거부한다 — 대소문자 변형도 포함이다(별칭은 정확히 일치할 때만 통한다).

    요청 파싱 중이면 이 `ValueError` 가 422 가 된다.
    """
    with pytest.raises(ValueError):
        FeedbackType(unknown)
