"""domain/models/member — Member 의 이름·이메일 값 규칙 테스트.

`Store` 와 자리가 갈린다 — 이 엔티티는 값객체를 품고 있어서, 값 제약의 소유자가 둘이다.

    name    스칼라라 엔티티가 진다 (Store.change_profile 과 같은 모양)
    Email   값객체가 자기 불변식을 진다
    Phone   이미 9~11자리를 진다 (건드리지 않는다)
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.common.error import AppException, MemberErrorCode
from app.core.domain.models.member.member import Email, Member, OauthProvider


NOW = datetime(2026, 7, 30, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(days=1)


def _member(**overrides) -> Member:
    defaults = dict(
        oauth_provider=OauthProvider.KAKAO,
        oauth_subject="kakao-1",
        name="홍길동",
        now=NOW,
    )
    defaults.update(overrides)
    return Member.register(**defaults)


class TestNameLength:
    def test_상한을_넘기면_거부한다(self):
        with pytest.raises(AppException) as exc:
            _member().change_profile(name="가" * 41, now=LATER)
        assert exc.value.error_code is MemberErrorCode.MEMBER_PROFILE_FIELD_TOO_LONG

    def test_상한_정확히는_통과한다(self):
        m = _member()
        m.change_profile(name="가" * 40, now=LATER)
        assert len(m.name) == 40

    def test_생성에도_같은_상한이_걸린다(self):
        with pytest.raises(AppException) as exc:
            _member(name="가" * 41)
        assert exc.value.error_code is MemberErrorCode.MEMBER_PROFILE_FIELD_TOO_LONG

    def test_한글자_이름은_통과한다(self):
        # provider 가 주는 값이라 사용자 오타가 아니고, 실제로 한 글자 이름이 있을 수 있다.
        # 최소는 느슨하게 — 막아서 얻는 것보다 정상 입력을 막아 잃는 것이 크다.
        m = _member(name="김")
        assert m.name == "김"

    def test_빈_이름은_기본값으로_채운다(self):
        # 이름 없는 회원은 만들지 않는다는 기존 규칙 — 길이 검사보다 먼저 걸린다.
        m = _member(name="   ")
        assert m.name == "사용자"

    def test_앞뒤_공백은_다듬는다(self):
        # 같은 이름이 표기만 달라 검색에서 갈리지 않게.
        m = _member(name="김철수")
        m.change_profile(name="  홍길동  ", now=LATER)
        assert m.name == "홍길동"

    def test_공백만_다른_같은_이름은_변경이_아니다(self):
        # 다듬은 뒤 비교하므로 "  홍길동  " 는 "홍길동" 와 같은 값이다.
        # 무변경은 조용한 no-op 이라(은수 결정 2026-07-31) `updated_at` 으로 판정한다.
        m = _member(name="홍길동")
        before = m.updated_at

        m.change_profile(name="  홍길동  ", now=LATER)

        assert m.name == "홍길동"
        assert m.updated_at == before

    def test_다듬은_뒤_길이를_잰다(self):
        m = _member()
        m.change_profile(name="  " + "가" * 40 + "  ", now=LATER)
        assert len(m.name) == 40

    def test_복원_경로는_상한을_통과시킨다(self):
        # 옛 행에 긴 이름이 있어도 조회가 터지지 않아야 한다 — 검사는 쓰기에만 있다.
        m = Member(
            id=uuid4(),
            oauth_provider=OauthProvider.KAKAO,
            oauth_subject="kakao-1",
            name="가" * 500,
            created_at=NOW,
            updated_at=NOW,
        )
        assert len(m.name) == 500


class TestEmailLength:
    def test_상한을_넘기면_거부한다(self):
        # RFC 5321 의 주소 상한이 254 다. 값객체가 자기 불변식으로 진다.
        long_local = "a" * 250
        with pytest.raises(ValidationError):
            Email.model_validate(f"{long_local}@x.com")

    def test_상한_안이면_통과한다(self):
        local = "a" * 240
        email = Email.model_validate(f"{local}@x.com")
        assert email.value.endswith("@x.com")

    def test_형식_검증은_그대로다(self):
        for bad in ("no-at-sign", "@domain.com", "local@"):
            with pytest.raises(ValidationError):
                Email.model_validate(bad)

    def test_정규화도_그대로다(self):
        assert Email.model_validate("  TestUser@Example.COM  ").value == "testuser@example.com"
