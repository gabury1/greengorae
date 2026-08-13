"""domain/models/member — Membership 엔티티의 판정·전이 테스트.

이 엔티티가 소유하는 것은 **한 행으로 판정되는 것**뿐이다. "매장에 owner 가 남는가"(여러 행)와
"회원·매장이 연결 가능한가"(두 엔티티에 걸침)는 `membership_rules_service` 가 지며 여기서
다루지 않는다.
"""

from datetime import datetime, timedelta, timezone
from uuid import uuid4

import pytest

from app.common.error import AppException, MembershipErrorCode
from app.core.domain.models.member.enums import MembershipStatus, StoreRole
from app.core.domain.models.member.membership import Membership


NOW = datetime(2026, 7, 30, 0, 0, tzinfo=timezone.utc)
LATER = NOW + timedelta(days=1)


def _granted(**overrides) -> Membership:
    """기본 부여 상태의 소속. 개별 필드는 overrides 로 덮는다."""
    defaults = dict(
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
        assert exc.value.error_code is MembershipErrorCode.MEMBERSHIP_CONFLICT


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
        assert exc.value.error_code is MembershipErrorCode.MEMBERSHIP_CONFLICT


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
        assert exc.value.error_code is MembershipErrorCode.MEMBERSHIP_CONFLICT

    def test_보관된_소속의_역할은_못_바꾼다(self):
        # 살아 있지 않은 소속의 역할을 고치는 것은 뜻이 없다 — 되살린 뒤에 바꾼다.
        m = _granted()
        m.archive(now=LATER)
        with pytest.raises(AppException) as exc:
            m.change_role(StoreRole.OWNER, now=LATER)
        assert exc.value.error_code is MembershipErrorCode.MEMBERSHIP_CONFLICT

    def test_승격과_강등을_가리지_않는다(self):
        # 역할에 위계가 없다 — 방향으로 허용을 가르면 두 경로의 권한 검사가 갈린다.
        up = _granted(role=StoreRole.VIEWER)
        up.change_role(StoreRole.OWNER, now=LATER)
        down = _granted(role=StoreRole.OWNER)
        down.change_role(StoreRole.VIEWER, now=LATER)
        assert up.store_role is StoreRole.OWNER
        assert down.store_role is StoreRole.VIEWER


class TestChange:
    """PATCH 한 건이 전이 셋으로 풀리는 자리 — 2026-08-07 에 응용 층에서 이리 옮겼다.

    유스케이스를 거치는 같은 계약의 그물이 `test_dashboard_member_usecases` 에,
    실 DB 통합 그물이 `test_dashboard_member_api_db` 에 따로 있다. 여기서는 엔티티
    한 인스턴스만으로 재는 것 — 전이 순서, 스냅샷, 멱등 필터 — 을 진다.
    """

    def test_시그니처가_채널이_보낼_수_있는_필드와_같다(self):
        """`change` 의 인자 = 요청이 보낼 수 있는 필드. 호출부가 `**fields` 로 언팩한다.

        NOTE 갈리면 안 되는 짝이다 — 채널에만 있는 키는 `TypeError` 가 되어 500 이 되고,
        엔티티에만 있는 인자는 영영 안 불린다. 회원 쪽
        (`test_member_entity.test_the_signature_mirrors_the_fields_the_channel_can_send`)
        과 같은 그물이고, 소속에는 2026-08-07 갈래 이사 때 생겼다.
        """
        import inspect

        from app.core.adapters.inbound.dto.dashboard_request import UpdateDashboardMembershipRequest

        accepted = set(inspect.signature(Membership.change).parameters) - {"self", "now"}
        assert accepted == set(UpdateDashboardMembershipRequest.model_fields)

    def test_결합요청은_되살린_뒤_역할을_옮긴다(self):
        # `change_role` 이 보관된 소속을 거부하므로 되살리기가 먼저여야 한다.
        m = _granted(role=StoreRole.STAFF)
        m.archive(now=NOW)

        m.change(now=LATER, store_role="owner", status="active")

        assert m.is_active() and m.store_role is StoreRole.OWNER

    def test_보관으로_가는_결합요청은_역할을_먼저_옮긴다(self):
        # 반대 방향. 보관을 먼저 하면 그 다음 역할 변경이 같은 이유로 거부된다.
        m = _granted(role=StoreRole.STAFF)

        m.change(now=LATER, store_role="viewer", status="archived")

        assert m.store_role is StoreRole.VIEWER
        assert m.status is MembershipStatus.ARCHIVED

    @pytest.mark.parametrize(
        ("seed_role", "fields", "expected_role"),
        [
            (StoreRole.STAFF, {"store_role": "manager"}, StoreRole.MANAGER),
            (StoreRole.OWNER, {"store_role": "manager"}, StoreRole.MANAGER),
            (StoreRole.OWNER, {"store_role": "staff"}, StoreRole.STAFF),
            (StoreRole.STAFF, {"store_role": "manager", "status": "archived"}, StoreRole.MANAGER),
        ],
    )
    def test_보관된_채로_역할만_바뀐다(self, seed_role, fields, expected_role):
        """보관된 소속의 역할 변경은 통과하고 **보관인 채로 남는다** — ①의 되살리기는 임시다.

        2026-08-01 라이브 Postgres 차분 스윕으로 실측한 네 조합이다. ①의 조건이 "요청이
        활성화인가"만 보면 넷 다 MEMBERSHIP_CONFLICT 로 떨어진다.
        """
        m = _granted(role=seed_role)
        m.archive(now=NOW)

        m.change(now=LATER, **fields)

        assert m.store_role is expected_role
        assert m.status is MembershipStatus.ARCHIVED

    def test_was_archived_는_스냅샷이다(self):
        """③이 "원래 보관이었나"를 실시간 `is_active()` 로 읽으면 안 된다.

        ①이 임시로 되살린 뒤에는 그 값이 이미 활성이라, 되돌릴 근거가 사라진다 —
        보관된 소속의 역할만 옮긴 요청이 활성으로 새어 나간다.
        """
        m = _granted(role=StoreRole.STAFF)
        m.archive(now=NOW)

        m.change(now=LATER, store_role="manager")

        assert m.status is MembershipStatus.ARCHIVED

    def test_멱등_재전이는_전이_메서드에_닿지_않는다(self):
        """이미 그 역할·상태인 소속에 같은 값을 보내도 거절이 아니다 — 구 계약 보존.

        `archive`·`change_role`·`reactivate` 셋은 같은 값으로의 재전이를
        MEMBERSHIP_CONFLICT 로 거부하므로, 필터를 걷으면 여기가 빨개진다. 구
        구현(화이트리스트 UPDATE)은 200 이었다.
        """
        active = _granted(role=StoreRole.MANAGER)
        active.change(now=LATER, store_role="manager", status="active")
        assert active.store_role is StoreRole.MANAGER
        assert active.status is MembershipStatus.ACTIVE

        archived = _granted(role=StoreRole.MANAGER)
        archived.archive(now=NOW)
        archived.change(now=LATER, store_role="manager", status="archived")
        assert archived.status is MembershipStatus.ARCHIVED

    def test_아무_전이도_없으면_수정시각도_안_움직인다(self):
        """엔티티 안에서는 no-op 이 정말 no-op 이다.

        `updated_at` 이 오르는 것은 U 의 통짜 UPDATE 때문이고(구 동작 그대로), 이
        메서드가 찍는 것이 아니다. 여기가 움직이면 전이 메서드가 불렸다는 뜻이다.
        """
        m = _granted(role=StoreRole.MANAGER)
        m.archive(now=NOW)

        m.change(now=LATER, status="archived")

        assert m.updated_at == NOW
