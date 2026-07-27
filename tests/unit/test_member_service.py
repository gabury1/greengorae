"""app.core.domain.services.member_service의 순수 판정 함수 8개 단위 테스트.

member_service.py는 DB 조회(conn)를 전혀 받지 않고, 이미 조회된 값(bool·str|None·datetime)만
받아 AppException을 직접 던지는 무상태 모듈 함수 모음이다(domain layer). 각 함수가 어떤
에러코드로 실패하는지를 계약으로 단언한다 — Exception 부품 §6이 말하는 "에러코드는
계약"이므로, 성공/거부뿐 아니라 거부 시 실리는 정확한 코드까지 확인해야 회귀를 잡는다.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.common.error import AppException, AuthErrorCode, MemberErrorCode, StoreErrorCode
from app.core.domain.services.member_service import (
    ensure_invitation_member_allowed,
    ensure_invitation_not_expired,
    ensure_invitation_not_revoked,
    ensure_invitation_not_used,
    ensure_invitation_store_active,
    ensure_no_active_membership,
    ensure_store_exists,
    ensure_store_invitable,
    is_connectable_store_status,
)

NOW = datetime(2026, 1, 1, tzinfo=timezone.utc)


class TestIsConnectableStoreStatus:
    def test_active_and_onboarding_are_connectable(self):
        assert is_connectable_store_status("ACTIVE") is True
        assert is_connectable_store_status("ONBOARDING") is True

    def test_other_statuses_are_not_connectable(self):
        assert is_connectable_store_status("ARCHIVED") is False
        assert is_connectable_store_status("INACTIVE") is False


class TestEnsureStoreInvitable:
    def test_active_status_passes(self):
        ensure_store_invitable("ACTIVE")  # raise 없이 통과

    def test_missing_store_raises_store_not_found(self):
        with pytest.raises(AppException) as exc_info:
            ensure_store_invitable(None)
        assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND

    def test_non_operating_status_raises_member_store_not_connectable(self):
        with pytest.raises(AppException) as exc_info:
            ensure_store_invitable("ARCHIVED")
        assert exc_info.value.error_code == MemberErrorCode.STORE_NOT_CONNECTABLE


class TestEnsureStoreExists:
    def test_found_passes(self):
        ensure_store_exists(True)

    def test_not_found_raises_store_not_found(self):
        with pytest.raises(AppException) as exc_info:
            ensure_store_exists(False)
        assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND


class TestEnsureInvitationNotRevoked:
    def test_not_revoked_passes(self):
        ensure_invitation_not_revoked(None)

    def test_revoked_raises_auth_invite_revoked(self):
        with pytest.raises(AppException) as exc_info:
            ensure_invitation_not_revoked(NOW)
        assert exc_info.value.error_code == AuthErrorCode.AUTH_INVITE_REVOKED


class TestEnsureInvitationNotUsed:
    def test_unused_passes(self):
        ensure_invitation_not_used(None)

    def test_used_raises_auth_invite_already_used(self):
        with pytest.raises(AppException) as exc_info:
            ensure_invitation_not_used(NOW)
        assert exc_info.value.error_code == AuthErrorCode.AUTH_INVITE_ALREADY_USED


class TestEnsureInvitationNotExpired:
    def test_not_yet_expired_passes(self):
        ensure_invitation_not_expired(NOW + timedelta(hours=1), NOW)

    def test_boundary_exact_match_passes(self):
        # expires_at < now 만 만료 — 같은 시각이면 아직 유효(경계값).
        ensure_invitation_not_expired(NOW, NOW)

    def test_expired_raises_auth_invite_expired(self):
        with pytest.raises(AppException) as exc_info:
            ensure_invitation_not_expired(NOW - timedelta(seconds=1), NOW)
        assert exc_info.value.error_code == AuthErrorCode.AUTH_INVITE_EXPIRED


class TestEnsureInvitationStoreActive:
    def test_active_passes(self):
        ensure_invitation_store_active("ONBOARDING")

    def test_inactive_raises_auth_store_not_active(self):
        with pytest.raises(AppException) as exc_info:
            ensure_invitation_store_active("ARCHIVED")
        assert exc_info.value.error_code == AuthErrorCode.AUTH_STORE_NOT_ACTIVE


class TestEnsureInvitationMemberAllowed:
    def test_active_not_withdrawn_passes(self):
        ensure_invitation_member_allowed("active", None)

    def test_non_active_status_raises_auth_member_not_allowed(self):
        with pytest.raises(AppException) as exc_info:
            ensure_invitation_member_allowed("suspended", None)
        assert exc_info.value.error_code == AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED

    def test_withdrawn_raises_auth_member_not_allowed(self):
        with pytest.raises(AppException) as exc_info:
            ensure_invitation_member_allowed("active", NOW)
        assert exc_info.value.error_code == AuthErrorCode.AUTH_MEMBER_NOT_ALLOWED


class TestEnsureNoActiveMembership:
    def test_no_existing_membership_passes(self):
        ensure_no_active_membership(False)

    def test_existing_membership_raises_auth_member_already_has_store(self):
        with pytest.raises(AppException) as exc_info:
            ensure_no_active_membership(True)
        assert exc_info.value.error_code == AuthErrorCode.AUTH_MEMBER_ALREADY_HAS_STORE
