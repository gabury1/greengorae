"""Member가 품는 값(Email·Phone)의 단위 테스트.

지금 회원 정보는 대부분 null이다. 값이 실제로 쌓이기 전에 규칙을 세워두면, 나중에
"어떤 건 대문자 이메일, 어떤 건 하이픈 있는 번호"로 갈린 데이터를 뒤늦게 치우지 않아도 된다.

규칙은 **일부러 관대하다.** 저장된 옛 값이 새 규칙을 어기면 조회가 통째로 터지는데
(Vo 부품 §7), 그건 코드만 봐선 안 보이는 고장이다. 그래서 형식을 촘촘히 따지지 않고
"명백히 값이 아닌 것"만 막는다 — 이메일은 @ 하나, 전화는 숫자 길이.
"""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.domain.models.member.member import Email, Member, Phone

NOW = "2026-01-01T00:00:00Z"


def _member(**kwargs) -> Member:
    return Member(
        id="018ff6f2-7b4a-7000-8d84-54c93f5b8a67",
        name="테스트 회원",
        oauth_provider="google",
        oauth_subject="google-subject-1",
        created_at=NOW,
        updated_at=NOW,
        **kwargs,
    )


class TestEmail:
    def test_normalizes_case_and_surrounding_space(self):
        # 같은 주소가 대소문자·공백 때문에 다른 값으로 쌓이는 걸 생성 시점에 막는다.
        assert Email(value="  Owner@Example.COM  ").value == "owner@example.com"

    def test_rejects_value_without_at_sign(self):
        with pytest.raises(ValidationError):
            Email(value="ownerexample.com")

    def test_rejects_empty_local_or_domain(self):
        with pytest.raises(ValidationError):
            Email(value="@example.com")
        with pytest.raises(ValidationError):
            Email(value="owner@")

    def test_rejects_blank(self):
        with pytest.raises(ValidationError):
            Email(value="   ")

    def test_equal_by_value(self):
        # 정체성이 없다 — 값이 같으면 같은 것이고 서로 바꿔 써도 된다.
        assert Email(value="a@b.com") == Email(value="A@B.com")

    def test_is_frozen(self):
        email = Email(value="a@b.com")
        with pytest.raises(ValidationError):
            email.value = "c@d.com"


class TestPhone:
    def test_strips_separators_and_keeps_digits(self):
        assert Phone(value="010-1234-5678").value == "01012345678"
        assert Phone(value="02 123 4567").value == "021234567"

    def test_drops_country_code(self):
        # +82 10-1234-5678 은 국내 표기 01012345678 과 같은 번호다. 다른 값으로 쌓이면 안 된다.
        assert Phone(value="+82 10-1234-5678").value == "01012345678"

    def test_rejects_too_short_or_too_long(self):
        with pytest.raises(ValidationError):
            Phone(value="1234")
        with pytest.raises(ValidationError):
            Phone(value="0101234567890")

    def test_rejects_letters(self):
        with pytest.raises(ValidationError):
            Phone(value="010-ABCD-5678")

    def test_equal_by_value_regardless_of_formatting(self):
        assert Phone(value="010-1234-5678") == Phone(value="01012345678")


class TestMemberHoldsValues:
    """엔티티는 값이 유효한지 판정하지 않는다 — 품은 값의 몫이다(Entity 부품 §8)."""

    def test_accepts_plain_strings_and_narrows_them(self):
        member = _member(email="  Owner@Example.COM ", phone="010-1234-5678")
        assert member.email == Email(value="owner@example.com")
        assert member.phone == Phone(value="01012345678")

    def test_both_stay_optional(self):
        # 지금 대부분의 회원 정보가 null이다. 값이 없는 것은 규칙 위반이 아니다.
        member = _member()
        assert member.email is None
        assert member.phone is None

    def test_invalid_value_is_rejected_at_entity_boundary(self):
        with pytest.raises(ValidationError):
            _member(email="not-an-email")
