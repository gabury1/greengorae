"""domain/models/member — Membership 엔티티의 판정·전이 테스트.

이 엔티티가 소유하는 것은 **한 행으로 판정되는 것**뿐이다. "매장에 owner 가 남는가"(여러 행)와
"회원·매장이 연결 가능한가"(두 엔티티에 걸침)는 `membership_rules_service` 가 지며 여기서
다루지 않는다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, MemberErrorCode
from app.core.domain.models.member.enums import MembershipStatus, StoreRole
from app.core.domain.models.member.membership import Membership


NOW = datetime(2026, 7, 30, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(days=1)


def _granted(**overrides) -> Membership:
    """기본 부여 상태의 소속. 개별 필드는 overrides 로 덮는다."""
    defaults = dict(
        id=uuid4(),
        member_id=uuid4(),
        store_id=uuid4(),
        role=StoreRole.STAFF,
        now=NOW,
    )
    defaults.update(overrides)
    return Membership.grant(**defaults)


class TestGrant:
    def test_부여직후에는_활성이다(self):
        assert _granted().status is MembershipStatus.ACTIVE
        assert _granted().is_active() is True

    def test_요청한_역할을_갖는다(self):
        assert _granted(role=StoreRole.OWNER).store_role is StoreRole.OWNER

    def test_생성시각과_수정시각이_같다(self):
        m = _granted()
        assert m.created_at == NOW and m.updated_at == NOW


class TestHasRole:
    def test_같은_역할이면_참(self):
        assert _granted(role=StoreRole.MANAGER).has_role(StoreRole.MANAGER) is True

    def test_다른_역할이면_거짓(self):
        assert _granted(role=StoreRole.MANAGER).has_role(StoreRole.VIEWER) is False


class TestArchive:
    def test_보관하면_상태가_바뀌고_시각이_갱신된다(self):
        m = _granted()
        m.archive(now=LATER)
        assert m.status is MembershipStatus.ARCHIVED
        assert m.is_active() is False
        assert m.updated_at == LATER

    def test_이미_보관됐으면_거부한다(self):
        # 같은 상태로 다시 가는 것은 전이가 아니다 — Member 엔티티와 같은 기준.
        m = _granted()
        m.archive(now=LATER)
        with pytest.raises(AppException) as exc:
            m.archive(now=LATER)
        assert exc.value.error_code is MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT


class TestReactivate:
    def test_보관된_것을_되살릴_수_있다(self):
        # 매장 보관(StoreStatus.ARCHIVED)과 달리 소속 보관은 종착역이 아니다.
        m = _granted()
        m.archive(now=LATER)
        m.reactivate(now=LATER)
        assert m.status is MembershipStatus.ACTIVE
        assert m.is_active() is True

    def test_이미_활성이면_거부한다(self):
        m = _granted()
        with pytest.raises(AppException) as exc:
            m.reactivate(now=LATER)
        assert exc.value.error_code is MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT


class TestChangeRole:
    def test_역할을_바꾸면_시각이_갱신된다(self):
        m = _granted(role=StoreRole.STAFF)
        m.change_role(StoreRole.MANAGER, now=LATER)
        assert m.store_role is StoreRole.MANAGER
        assert m.updated_at == LATER

    def test_같은_역할이면_거부한다(self):
        m = _granted(role=StoreRole.STAFF)
        with pytest.raises(AppException) as exc:
            m.change_role(StoreRole.STAFF, now=LATER)
        assert exc.value.error_code is MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT

    def test_보관된_소속의_역할은_못_바꾼다(self):
        # 살아 있지 않은 소속의 역할을 고치는 것은 뜻이 없다 — 되살린 뒤에 바꾼다.
        m = _granted()
        m.archive(now=LATER)
        with pytest.raises(AppException) as exc:
            m.change_role(StoreRole.OWNER, now=LATER)
        assert exc.value.error_code is MemberErrorCode.DASHBOARD_MEMBERSHIP_CONFLICT

    def test_승격과_강등을_가리지_않는다(self):
        # 역할에 위계가 없다 — 방향으로 허용을 가르면 두 경로의 권한 검사가 갈린다.
        up = _granted(role=StoreRole.VIEWER)
        up.change_role(StoreRole.OWNER, now=LATER)
        down = _granted(role=StoreRole.OWNER)
        down.change_role(StoreRole.VIEWER, now=LATER)
        assert up.store_role is StoreRole.OWNER
        assert down.store_role is StoreRole.VIEWER
