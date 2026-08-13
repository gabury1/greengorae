"""domain/models/member — StoreInvitation 엔티티의 판정·전이 테스트.

이 엔티티가 소유하는 것은 **한 행으로 판정되는 것**뿐이다. "매장×역할당 열린 초대는 하나"는
여러 행에 걸친 제약이라 저장소의 부분 UNIQUE 가 지고, "이 매장이 초대를 낼 수 있는 상태인가"는
매장 어휘가 진다(`StoreStatus.is_connectable`).
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, MembershipErrorCode
from app.core.domain.models.member.enums import StoreRole
from app.core.domain.models.member.store_invitation import (
    InviteCode,
    InviteCodeHash,
    StoreInvitation,
)


NOW = datetime(2026, 7, 30, 0, 0, tzinfo=timezone.utc)
TTL = timedelta(days=7)


def _issued(**overrides) -> StoreInvitation:
    """기본 발급 상태의 초대. 개별 필드는 overrides 로 덮는다."""
    defaults = dict(
        store_id=uuid4(),
        code_hash="73a370509b33f7d64369bf097335b57c4021bd28e33a3f12c1b622fd62222374",
        role=StoreRole.OWNER,
        now=NOW,
        ttl=TTL,
        created_by_member_id=uuid4(),
    )
    defaults.update(overrides)
    return StoreInvitation.issue(**defaults)


class TestIssue:
    def test_expires_at은_발급시각에_ttl을_더한_값이다(self):
        assert _issued().expires_at == NOW + TTL

    def test_발급직후에는_폐기도_사용도_안_됐다(self):
        inv = _issued()
        assert inv.revoked_at is None and inv.used_at is None

    def test_발급직후에는_쓸_수_있다(self):
        assert _issued().is_usable(NOW) is True


class TestIsExpired:
    def test_만료전이면_거짓(self):
        assert _issued().is_expired(NOW + TTL - timedelta(seconds=1)) is False

    def test_만료시각_정각이면_참(self):
        # RefreshToken 과 같은 경계(`<=`) — 시계가 조금 어긋나도 죽은 키가 통과하지 않게.
        assert _issued().is_expired(NOW + TTL) is True

    def test_만료시각을_지나면_만료다(self):
        assert _issued().is_expired(NOW + TTL + timedelta(seconds=1)) is True


class TestRevoke:
    def test_폐기하면_시각이_기록된다(self):
        inv = _issued()
        inv.revoke(now=NOW + timedelta(days=1))
        assert inv.is_revoked() is True
        assert inv.revoked_at == NOW + timedelta(days=1)

    def test_폐기는_멱등이고_최초시각을_보존한다(self):
        inv = _issued()
        first = NOW + timedelta(days=1)
        inv.revoke(now=first)
        inv.revoke(now=NOW + timedelta(days=2))
        assert inv.revoked_at == first

    def test_되살리는_전이는_없다(self):
        assert not hasattr(StoreInvitation, "unrevoke")


class TestUse:
    def test_사용하면_시각이_기록된다(self):
        inv = _issued()
        inv.use(now=NOW + timedelta(days=1))
        assert inv.is_used() is True
        assert inv.used_at == NOW + timedelta(days=1)

    def test_이미_사용됐으면_거부한다(self):
        # 폐기와 달리 사용은 멱등이 아니다 — 연결 키는 한 번만 소비된다.
        inv = _issued()
        inv.use(now=NOW)
        with pytest.raises(AppException) as exc:
            inv.use(now=NOW)
        assert exc.value.error_code is MembershipErrorCode.INVITE_ALREADY_USED

    def test_폐기된_초대는_못_쓴다(self):
        inv = _issued()
        inv.revoke(now=NOW)
        with pytest.raises(AppException) as exc:
            inv.use(now=NOW)
        assert exc.value.error_code is MembershipErrorCode.INVITE_REVOKED

    def test_만료된_초대는_못_쓴다(self):
        inv = _issued()
        with pytest.raises(AppException) as exc:
            inv.use(now=NOW + TTL + timedelta(seconds=1))
        assert exc.value.error_code is MembershipErrorCode.INVITE_EXPIRED


class TestIsUsable:
    def test_폐기됐으면_거짓(self):
        inv = _issued()
        inv.revoke(now=NOW)
        assert inv.is_usable(NOW) is False

    def test_사용됐으면_거짓(self):
        inv = _issued()
        inv.use(now=NOW)
        assert inv.is_usable(NOW) is False

    def test_만료됐으면_거짓(self):
        assert _issued().is_usable(NOW + TTL + timedelta(seconds=1)) is False


class TestEnsureUsable:
    def test_쓸_수_있으면_조용히_통과한다(self):
        _issued().ensure_usable(now=NOW)

    def test_실패_원인을_가려_던진다(self):
        # 저장소가 원인별로 다른 코드를 내보내고 있어, 그 진단을 엔티티가 그대로 물려받는다.
        revoked = _issued()
        revoked.revoke(now=NOW)
        used = _issued()
        used.use(now=NOW)

        for inv, now, expected in (
            (revoked, NOW, MembershipErrorCode.INVITE_REVOKED),
            (used, NOW, MembershipErrorCode.INVITE_ALREADY_USED),
            (_issued(), NOW + TTL + timedelta(seconds=1), MembershipErrorCode.INVITE_EXPIRED),
        ):
            with pytest.raises(AppException) as exc:
                inv.ensure_usable(now=now)
            assert exc.value.error_code is expected

    def test_폐기와_사용이_겹치면_폐기가_먼저_보고된다(self):
        # 저장소의 판정 순서(revoked → used → expired)를 그대로 지킨다.
        inv = _issued()
        inv.revoke(now=NOW)
        object.__setattr__(inv, "used_at", NOW)
        with pytest.raises(AppException) as exc:
            inv.ensure_usable(now=NOW)
        assert exc.value.error_code is MembershipErrorCode.INVITE_REVOKED


class TestInviteCode:
    """평문 연결 키의 값 규칙 — 이 값은 **전화로 오간다**."""

    def test_대소문자와_공백이_달라도_같은_해시다(self):
        # 이 파일이 재는 것 중 제일 중요한 자리다. 점주가 받아친 키가 발급된 것과
        # 대소문자만 달라도 합류가 돼야 한다 — 안 접으면 증상이 "발급한 키로 합류가
        # 안 된다" 하나뿐이고 예외도 로그도 없다.
        assert InviteCode(value="AB7X").hashed(secret="s") == InviteCode(value="  ab7x  ").hashed(secret="s")

    def test_시크릿이_다르면_다른_해시다(self):
        # 발급 쪽과 소비 쪽이 같은 시크릿을 받아야 하는 이유가 이것이다.
        assert InviteCode(value="AB7X").hashed(secret="s1") != InviteCode(value="AB7X").hashed(secret="s2")

    def test_생성은_대문자_알파벳에서만_고른다(self):
        # **wire 계약이다.** 필드에서 소문자로 접으면 발급 응답의 connection_key 가
        # 조용히 소문자로 바뀐다 — 접는 자리는 `hashed()` 하나여야 한다.
        code = InviteCode.generate()
        assert len(code.value) == InviteCode.LENGTH
        assert all(ch in InviteCode.ALPHABET for ch in code.value)

    def test_혼동_문자를_알파벳에서_뺀다(self):
        # I·L·O·U·0·1 은 전화로 불러 줄 때 서로 헷갈린다. 이 목록이 흔들리면
        # `hashed()` 의 소문자 접기로는 못 막는 혼동(1↔l, 0↔O)이 생긴다.
        assert not (set("ILOU01") & set(InviteCode.ALPHABET))

    def test_형식은_검증하지_않는다(self):
        # 소비 경로가 사람이 받아친 아무 문자열이나 받고, 못 찾으면
        # INVITE_INVALID 로 접는 것이 오늘의 계약이다. 여기서 조이면 그 요청이
        # 401 이 아니라 400 이 된다.
        assert InviteCode(value="아무거나!!").value == "아무거나!!"


class TestInviteCodeHash:
    """저장·대조 형태 — 평문과 타입이 갈리는 것이 이 Vo 의 존재 이유다."""

    def test_소문자_16진_64자만_받는다(self):
        with pytest.raises(ValueError):
            InviteCodeHash(value="hash-1")

    def test_대문자_16진도_거부한다(self):
        # 저장된 값이 소문자라 대문자를 받아 주면 같은 해시가 두 모양으로 산다.
        with pytest.raises(ValueError):
            InviteCodeHash(value="A" * 64)

    def test_해싱_결과는_그대로_통과한다(self):
        assert InviteCode.generate().hashed(secret="s")  # 검증을 통과한다는 것 자체가 단언
