"""app.core.domain.services.member.membership_rules_service의 순수 판정 함수 4개 단위 테스트.

이 파일이 스스로 "그래야 DB 없이 단위 테스트할 수 있고"라고 적어놓고 테스트가 하나도
없었다(halt 처리 ② 이전). 이미 조회된 값(bool·str|None)만 인자로 받는 무상태 함수라 conn
없이 바로 호출·단언할 수 있다. 각 판정이 실패 시 어느 MemberErrorCode/StoreErrorCode로
나가는지를 계약으로 단언한다 — 코드가 곧 클라이언트가 보는 응답이므로(Exception 부품 §6).
"""

from __future__ import annotations

import pytest

from app.common.error import AppException, MemberErrorCode, StoreErrorCode
from app.core.domain.services.member.membership_rules_service import (
    ensure_active_membership_role_matches,
    ensure_member_connectable,
    ensure_not_last_owner,
    ensure_store_connectable,
)


class TestEnsureActiveMembershipRoleMatches:
    """이미 활성인 소속에 같은 역할을 다시 요청하는 건 멱등, 다른 역할이면 충돌이다.

    이 판정은 조회 결과(현재 역할)만 보고 결정한다 — DB를 볼 필요가 없어 도메인 몫이다.
    """

    def test_same_role_is_idempotent(self):
        ensure_active_membership_role_matches(current_role="staff", requested_role="staff")

    def test_different_role_raises_active_membership_role_conflict(self):
        with pytest.raises(AppException) as exc_info:
            ensure_active_membership_role_matches(current_role="staff", requested_role="manager")
        assert exc_info.value.error_code == MemberErrorCode.DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT

    def test_owner_to_staff_downgrade_also_conflicts(self):
        # 승격/강등 방향과 무관하게 "역할 변경"은 이 경로가 아니라 멤버십 수정/owner 이전을 쓴다.
        with pytest.raises(AppException) as exc_info:
            ensure_active_membership_role_matches(current_role="owner", requested_role="staff")
        assert exc_info.value.error_code == MemberErrorCode.DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT


class TestEnsureNotLastOwner:
    def test_remaining_owner_exists_passes(self):
        ensure_not_last_owner(has_no_remaining_active_owner=False)

    def test_no_remaining_owner_raises_dashboard_last_owner_forbidden(self):
        with pytest.raises(AppException) as exc_info:
            ensure_not_last_owner(has_no_remaining_active_owner=True)
        assert exc_info.value.error_code == MemberErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN


class TestEnsureMemberConnectable:
    def test_connectable_member_passes(self):
        ensure_member_connectable(member_connectable=True)

    def test_not_connectable_raises_dashboard_user_not_found(self):
        with pytest.raises(AppException) as exc_info:
            ensure_member_connectable(member_connectable=False)
        assert exc_info.value.error_code == MemberErrorCode.DASHBOARD_USER_NOT_FOUND


class TestEnsureStoreConnectable:
    def test_active_status_passes(self):
        ensure_store_connectable(store_status="ACTIVE")

    def test_onboarding_status_passes(self):
        ensure_store_connectable(store_status="ONBOARDING")

    def test_missing_store_raises_store_not_found(self):
        with pytest.raises(AppException) as exc_info:
            ensure_store_connectable(store_status=None)
        assert exc_info.value.error_code == StoreErrorCode.STORE_NOT_FOUND

    def test_non_operating_status_raises_dashboard_membership_conflict(self):
        # 매장은 있지만 폐점(ARCHIVED) — member_service.ensure_store_invitable이 같은 조건에
        # MemberErrorCode.STORE_NOT_CONNECTABLE을 던지는 것과 달리, 이 경로(대시보드 소속
        # 생성/재활성)는 DASHBOARD_MEMBERSHIP_CONFLICT로 던진다(같은 조건, 다른 채널, 다른 코드).
        with pytest.raises(AppException) as exc_info:
            ensure_store_connectable(store_status="ARCHIVED")
        assert exc_info.value.error_code == MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT
