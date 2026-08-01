"""app.core.domain.services.member_service의 순수 판정 함수 단위 테스트.

member_service.py는 DB 조회(conn)를 전혀 받지 않고, 이미 조회된 값(bool·str|None·datetime)만
받아 AppException을 직접 던지는 무상태 모듈 함수 모음이다(domain layer). 각 함수가 어떤
에러코드로 실패하는지를 계약으로 단언한다 — Exception 부품 §6이 말하는 "에러코드는
계약"이므로, 성공/거부뿐 아니라 거부 시 실리는 정확한 코드까지 확인해야 회귀를 잡는다.

⚠️ **초대 한 행의 판정(폐기·사용·만료)은 여기서 안 잰다.** 그 규칙의 정본은 엔티티
(`StoreInvitation.ensure_usable`)이고 `tests/unit/test_store_invitation_entity.py` 가 잰다.
2026-08-02 전에는 같은 규칙의 사본이 member_service 에도 있어 이 파일이 그것을 붙들고
있었는데, 사본을 부르던 프로덕션 경로가 사라진 뒤로는 **엔티티에서 경계를 고쳐도 이쪽은
옛 규칙 그대로 초록**이었다. 사본과 함께 그 테스트도 걷었다 — 규칙 하나에 잣대 하나다.
"""

from __future__ import annotations

from datetime import datetime, timezone

import pytest

from app.common.error import AppException, AuthErrorCode, MemberErrorCode, StoreErrorCode
from app.core.domain.services.member_service import (
    ensure_invitation_member_allowed,
    ensure_invitation_store_active,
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
