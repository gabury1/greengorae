"""domain/models/auth — RefreshToken 엔티티의 판정·전이 테스트.

이 엔티티가 소유하는 것은 **한 행으로 판정되는 것**뿐이다. "회원당 활성 토큰 1개"와
폐기의 원자적 CAS 는 여러 행·경쟁 조건이라 저장소가 지키며, 여기서는 다루지 않는다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.core.domain.models.auth.refresh_token import RefreshToken


NOW = datetime(2026, 7, 30, 0, 0, tzinfo=timezone.utc)
TTL = timedelta(days=60)


def _issued(**overrides) -> RefreshToken:
    """기본 발급 상태의 토큰. 개별 필드는 overrides 로 덮는다."""
    defaults = dict(id=uuid4(), member_id=uuid4(), now=NOW, ttl=TTL)
    defaults.update(overrides)
    return RefreshToken.issue(**defaults)


class TestIssue:
    def test_expires_at은_발급시각에_ttl을_더한_값이다(self):
        token = _issued()
        assert token.expires_at == NOW + TTL

    def test_발급직후에는_폐기되지_않았다(self):
        assert _issued().revoked_at is None

    def test_created_at은_발급시각이다(self):
        assert _issued().created_at == NOW


class TestIsExpired:
    def test_만료전이면_거짓(self):
        token = _issued()
        assert token.is_expired(NOW + TTL - timedelta(seconds=1)) is False

    def test_만료시각_정각이면_참(self):
        # usecase 두 곳이 `expires_at <= now` 로 판정한다 — 경계는 만료로 친다.
        token = _issued()
        assert token.is_expired(NOW + TTL) is True

    def test_만료후면_참(self):
        token = _issued()
        assert token.is_expired(NOW + TTL + timedelta(seconds=1)) is True


class TestRevoke:
    def test_폐기하면_시각이_기록된다(self):
        token = _issued()
        token.revoke(now=NOW + timedelta(days=1))
        assert token.revoked_at == NOW + timedelta(days=1)
        assert token.is_revoked() is True

    def test_폐기는_멱등이고_최초시각을_보존한다(self):
        # 저장소의 coalesce(revoked_at, now()) 와 같은 뜻 — 감사 로그가 최초 시각을 근거로 삼는다.
        token = _issued()
        first = NOW + timedelta(days=1)
        token.revoke(now=first)
        token.revoke(now=NOW + timedelta(days=2))
        assert token.revoked_at == first

    def test_되살리는_전이는_없다(self):
        # 폐기는 되돌릴 수 없다 — 그 사실을 "메서드가 없다"로 표현한다.
        assert not hasattr(RefreshToken, "unrevoke")
        assert not hasattr(RefreshToken, "reinstate")


class TestIsUsable:
    def test_폐기도_만료도_아니면_참(self):
        assert _issued().is_usable(NOW) is True

    def test_폐기됐으면_거짓(self):
        token = _issued()
        token.revoke(now=NOW)
        assert token.is_usable(NOW) is False

    def test_만료됐으면_거짓(self):
        assert _issued().is_usable(NOW + TTL) is False


class TestMatches:
    def test_id와_소유자가_모두_같으면_참(self):
        token = _issued()
        assert token.matches(token_id=token.id, member_id=token.member_id) is True

    def test_id가_다르면_거짓(self):
        token = _issued()
        assert token.matches(token_id=uuid4(), member_id=token.member_id) is False

    def test_소유자가_다르면_거짓(self):
        token = _issued()
        assert token.matches(token_id=token.id, member_id=uuid4()) is False
