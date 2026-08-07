"""domain/models/auth — RefreshToken 엔티티의 판정·전이 테스트.

이 엔티티가 소유하는 것은 **한 행으로 판정되는 것**뿐이다. "회원당 활성 토큰 1개"는
여러 행에 걸친 주장이라 부분 유니크 `uq_refresh_tokens_active_member` 가 지고,
동시 요청의 직렬화는 U 슬롯의 `SELECT … FOR UPDATE` 가 진다 — 여기서는 다루지 않는다.

NOTE **여기가 초록인 것으로 충분하지 않다.** `revoke_for_rotation` 의 거절 가드는 운영
경로에서 재져야 의미가 있고, 그 그물은 `tests/unit/test_auth_usecases.py` 의
`test_refresh_of_a_row_revoked_after_the_precheck_is_rejected_and_commits_nothing` 과
`tests/integration/test_postgres_refresh_token_repository_db.py` 의 동시 회전 테스트다. 가드를
지웠을 때 그 둘이 빨개지는 것을 2026-08-02 에 뮤테이션으로 확인했다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, AuthErrorCode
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


class TestRevokeForRotation:
    """구 원자 `RefreshTokenRepository.rotate` 의 CAS 판정이 내려온 자리.

    `revoke` 와 갈리는 것은 멱등성 하나다 — 로그아웃은 중복 호출을 흡수해야 하고,
    회전은 흡수하면 훔친 토큰이 영원히 새 세션을 얻는다.
    """

    def test_살아있으면_폐기하고_시각을_기록한다(self):
        token = _issued()
        token.revoke_for_rotation(now=NOW + timedelta(days=1))
        assert token.revoked_at == NOW + timedelta(days=1)

    def test_이미_폐기됐으면_거절한다(self):
        token = _issued()
        first = NOW + timedelta(days=1)
        token.revoke(now=first)

        with pytest.raises(AppException) as exc_info:
            token.revoke_for_rotation(now=NOW + timedelta(days=2))

        assert exc_info.value.error_code == AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED
        # 거절이 상태를 건드리지 않는다 — 최초 폐기 시각이 감사 로그의 근거다.
        assert token.revoked_at == first

    def test_revoke_와_달리_멱등이_아니다(self):
        """두 전이의 차이를 한자리에서 못박는다 — 회전 경로가 `revoke` 로 바뀌는 것이
        실제 위험이고, 그때 이 대비가 무엇이 달라지는지를 말해 준다."""
        idempotent = _issued()
        idempotent.revoke(now=NOW + timedelta(days=1))
        idempotent.revoke(now=NOW + timedelta(days=2))  # 조용히 통과

        rejecting = _issued()
        rejecting.revoke(now=NOW + timedelta(days=1))
        with pytest.raises(AppException):
            rejecting.revoke_for_rotation(now=NOW + timedelta(days=2))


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
