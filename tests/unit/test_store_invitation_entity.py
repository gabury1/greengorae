"""domain/models/member — StoreInvitation 엔티티의 판정·전이 테스트.

이 엔티티가 소유하는 것은 **한 행으로 판정되는 것**뿐이다. "매장×역할당 열린 초대는 하나"는
여러 행에 걸친 제약이라 저장소의 부분 UNIQUE 가 지고, "이 매장이 초대를 낼 수 있는 상태인가"는
매장 엔티티에 걸쳐 있어 `member_service` 가 진다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, AuthErrorCode
from app.core.domain.models.member.enums import StoreRole
from app.core.domain.models.member.store_invitation import StoreInvitation


NOW = datetime(2026, 7, 30, 0, 0, tzinfo=timezone.utc)
TTL = timedelta(days=7)


def _issued(**overrides) -> StoreInvitation:
    """기본 발급 상태의 초대. 개별 필드는 overrides 로 덮는다."""
    defaults = dict(
        id=uuid4(),
        store_id=uuid4(),
        code_hash="hash-1",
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
        assert exc.value.error_code is AuthErrorCode.AUTH_INVITE_ALREADY_USED

    def test_폐기된_초대는_못_쓴다(self):
        inv = _issued()
        inv.revoke(now=NOW)
        with pytest.raises(AppException) as exc:
            inv.use(now=NOW)
        assert exc.value.error_code is AuthErrorCode.AUTH_INVITE_REVOKED

    def test_만료된_초대는_못_쓴다(self):
        inv = _issued()
        with pytest.raises(AppException) as exc:
            inv.use(now=NOW + TTL + timedelta(seconds=1))
        assert exc.value.error_code is AuthErrorCode.AUTH_INVITE_EXPIRED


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
            (revoked, NOW, AuthErrorCode.AUTH_INVITE_REVOKED),
            (used, NOW, AuthErrorCode.AUTH_INVITE_ALREADY_USED),
            (_issued(), NOW + TTL + timedelta(seconds=1), AuthErrorCode.AUTH_INVITE_EXPIRED),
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
        assert exc.value.error_code is AuthErrorCode.AUTH_INVITE_REVOKED
