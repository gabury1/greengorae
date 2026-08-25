"""app.core.domain.services.membership.MembershipRulesService 의 순수 판정 둘 단위 테스트.

이 파일이 스스로 "그래야 DB 없이 단위 테스트할 수 있고"라고 적어놓고 테스트가 하나도
없었다(halt 처리 ② 이전). 이미 조회된 값(bool)만 인자로 받고 포트를 안 들어서 conn
없이 바로 세워 부르고 단언할 수 있다. 각 판정이 실패 시 어느 MemberErrorCode로 나가는지를
계약으로 단언한다 — 코드가 곧 클라이언트가 보는 응답이므로(Exception 부품 §6).

NOTE **매장 쪽 게이트(`ensure_store_connectable`)는 2026-08-06 에 걷혔다.** 조건의 정본은
`StoreStatus.is_connectable` 이고, 그것을 감싸 코드를 싣던 두 줄은 유일한 호출부
(`adapters/outbound/persistence/membership_helpers.ensure_member_and_store_connectable`)로
인라인됐다. 그 4케이스를 재던 그물도 함께 옮겼다:
- ACTIVE·ONBOARDING 통과 / INACTIVE·ARCHIVED 거부라는 조건 자체
  → `tests/unit/test_store_entity.py::TestIsConnectable`
- 매장 없음 → `STORE_NOT_FOUND`, 비운영 → `MEMBERSHIP_CONFLICT` 라는 이 경로의 코드
  → `tests/integration/test_dashboard_member_api_db.py` (실 DB 로 게이트를 통째로 탄다)
"""

from __future__ import annotations

import pytest

from app.common.error import AppException, MemberErrorCode, MembershipErrorCode
from app.core.domain.services.membership.membership_rules_service import MembershipRulesService


class TestEnsureNotLastOwner:
    def test_remaining_owner_exists_passes(self):
        MembershipRulesService().ensure_not_last_owner(has_no_remaining_active_owner=False)

    def test_no_remaining_owner_raises_dashboard_last_owner_forbidden(self):
        with pytest.raises(AppException) as exc_info:
            MembershipRulesService().ensure_not_last_owner(has_no_remaining_active_owner=True)
        assert exc_info.value.error_code == MembershipErrorCode.LAST_OWNER_FORBIDDEN


class TestEnsureMemberConnectable:
    def test_connectable_member_passes(self):
        MembershipRulesService().ensure_member_connectable(member_connectable=True)

    def test_not_connectable_raises_dashboard_user_not_found(self):
        with pytest.raises(AppException) as exc_info:
            MembershipRulesService().ensure_member_connectable(member_connectable=False)
        assert exc_info.value.error_code == MemberErrorCode.MEMBER_NOT_FOUND
