"""domain · Entity — 소속.

회원이 **어느 매장에서 무슨 역할인지**를 추적한다. 회원과 매장을 잇는 관계 엔티티이고,
식별자로 추적되므로 역할이나 상태가 바뀌어도 같은 소속으로 남는다. 이 타입은 자기 한 행으로
판정되는 것만 진다 — 살아 있는가, 어떤 역할인가, 어디로 전이할 수 있는가.

- 상태는 **오간다**: 활성 ⇄ 보관. 보관은 물리 삭제가 아니라 전이이고 되돌릴 수 있다
  (매장의 `ARCHIVED` 가 종착역인 것과 다르다).
- 역할에는 **위계가 없다.** 승격·강등을 방향으로 가르지 않는다 — 가르면 두 경로의 권한 검사가
  갈린다. 어느 역할로든 바꿀 수 있고, 막는 것은 "같은 역할로 바꾸기"뿐이다.
- 한 회원이 **여러 매장에 동시에 활성**일 수 있다(다점포 점주·겸직). 매장별 중복만
  `uq_memberships_member_id_store_id` 가 막는다.
- **여러 행에 걸친 규칙은 여기서 지지 않는다.** "매장에 owner 가 하나는 남아야 한다"는
  다른 소속들을 세어야 알고, "회원·매장이 연결 가능한가"는 두 엔티티에 걸친다 — 둘 다
  `domain/services/membership/membership_rules_service.py` 가 진다.
- **"누가 이 소속을 고쳐도 되나"도 여기서 지지 않는다.** 어겨도 데이터는 모순되지 않고
  사람만 곤란해지는 규칙이라 인가 층 몫이다(자기 자신을 대상으로 하는 것은
  `common/authorization.forbid_self_target`).
- 저장 매핑(`MembershipRow`)과 짝이다. 두 어휘는 각각 `ck_memberships_store_role` ·
  `ck_memberships_status` CheckConstraint 와 같은 목록을 들고 있다.
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, MembershipErrorCode
from app.common.partial_update import NOT_SENT
from app.core.domain.models.member.enums.membership_status import MembershipStatus
from app.core.domain.models.member.enums.store_role import StoreRole


class Membership(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    id: UUID
    # member_id + store_id: 회원과 매장을 잇는 다대다 조인 엔티티의 양쪽 외래키.
    member_id: UUID
    store_id: UUID
    store_role: StoreRole
    status: MembershipStatus = MembershipStatus.ACTIVE
    created_at: datetime
    updated_at: datetime

    @classmethod
    def grant(
        cls,
        *,
        member_id: UUID,
        store_id: UUID,
        role: StoreRole,
        now: datetime,
    ) -> Membership:
        """회원에게 매장 소속을 부여한다.

        부여 가능 여부(회원이 쓸 수 있는 상태인가, 매장이 연결 가능한가)는 여기서 판정하지
        않는다 — 두 엔티티에 걸친 판정이라 도메인 서비스가 이미 걸렀다는 전제다.

        식별자는 여기서 만든다 — 내부 PK 라 밖에서 정해 줄 이유가 없고, 인자로 받으면
        엉뚱한 id(예: `member_id`)를 넣는 사고를 타입이 막지 못한다.

        Args:
            member_id: 소속될 회원.
            store_id: 소속될 매장.
            role: 부여할 역할.
            now: 부여 시각.
        Returns:
            활성 상태의 새 소속.
        """
        return cls(
            id=uuid7(),
            member_id=member_id,
            store_id=store_id,
            store_role=role,
            status=MembershipStatus.ACTIVE,
            created_at=now,
            updated_at=now,
        )

    def is_active(self) -> bool:
        """이 소속이 살아 있는가.

        Returns:
            활성이면 True. 세션 발급·권한 판정이 이 값을 전제한다.
        """
        return self.status is MembershipStatus.ACTIVE

    def has_role(self, role: StoreRole) -> bool:
        """이 소속의 역할이 주어진 역할과 같은가.

        위계를 보지 않는다 — "이상/이하"가 아니라 같은지만 본다.

        Args:
            role: 대조할 역할.
        Returns:
            같으면 True.
        """
        return self.store_role is role

    # ── 수정 — PATCH 한 건은 전이 셋으로 풀린다 ──────────────────────
    #
    # **전이 순서가 계약이다.** 결합 PATCH(역할+상태)를 한 트랜잭션으로 남기는 것이 저장소
    # U 슬롯을 여는 이유인데, 전이 메서드를 아무 순서로나 부르면 그 자체가 거절 사유를 만든다:
    # `change_role` 은 **보관된 소속을 거부한다** → 되살리기가 먼저여야 한다. 그런데 보관으로
    # 가는 결합 요청(`{store_role, status: archived}`)은 반대다 — 보관을 먼저 하면 그 다음
    # 역할 변경이 거부된다. 그래서 **활성인 동안 역할을 옮긴다**: 되살리기 → 역할 → 보관.
    # 구 어댑터는 두 컬럼을 한 `.values()` 로 동시에 찍어 순서가 없었고, 이 배치가 그 결과를
    # 그대로 낸다.
    #
    # NOTE **보관된 채로 머무는 역할 변경도 같은 규율을 탄다.** `{store_role}` 만 보낸(또는
    # `{store_role, status: archived}` 를 보낸) 보관된 소속은 최종 상태가 보관이지만 역할은
    # 바뀌어야 한다 — 구현이 화이트리스트 UPDATE 라 `('staff','archived')` 에
    # `{'store_role':'manager'}` 를 보내면 `('manager','archived')` 로 200 이었다(2026-08-01
    # 라이브 Postgres 차분 스윕으로 네 조합 실측). 그래서 ①의 조건은 "요청이 활성화인가"가
    # 아니라 "②가 살아 있는 동안 돌아야 하는가"다. 이때의 되살리기는 **임시**이고 ③이
    # 되돌린다 — 트랜잭션 밖에서는 보이지 않는다(U 가 mutate 전/후 스냅샷만 보고 불변식을
    # 세고, 저장은 통짜 UPDATE 한 번이다).
    #
    # NOTE **멱등 재전이는 전이 메서드에 닿기 전에 걸러진다** — 구 계약을 그대로 둔다.
    # 이미 그 역할·상태인 소속에 같은 값을 보내도 화이트리스트 UPDATE 는 200 이었는데,
    # `archive`·`change_role`·`reactivate` 셋은 그것을 `MEMBERSHIP_CONFLICT` 로 거부한다.
    # 그 엄격함을 여기서 켜면 **리팩터가 응답 계약을 조용히 바꾼다**(Aircon 파일럿의 판정 ⓐ,
    # "없애는 게 아니라 미룬다"와 같은 자리). 그래서 값이 실제로 달라질 때만 전이 메서드를
    # 부르고, 아무것도 안 달라지면 `change` 는 no-op 이다. 남은 창: no-op 이어도 U 의 통짜
    # UPDATE 는 발행되므로 `updated_at` 은 올라간다 — 이것도 구 동작 그대로다.

    def change(
        self,
        *,
        now: datetime,
        store_role: StoreRole | str = NOT_SENT,
        status: MembershipStatus | str = NOT_SENT,
    ) -> None:
        """PATCH 한 건을 적용한다 — **요청의 어느 키가 어느 전이인가**를 여기서 가른다.

        전에는 이 갈래가 응용 층(`membership_mutations.membership_mutation`)에 있었고,
        거기서 요청 dict 가 콜백을 낳고 그 콜백이 다시 엔티티를 부르는 층이 하나 더 있었다.
        갈래를 이리 옮기면 유즈케이스가 저장소 U 슬롯에 넘기는 것은
        `lambda membership: membership.change(now=now, **fields)` 한 줄이다(2026-08-07).

        **인자 이름이 곧 요청 필드명이다** — 호출부가 `**fields` 로 언팩하기 때문이다. 모르는
        키는 `TypeError` 가 되므로 채널(`UpdateDashboardMembershipRequest`, `extra="forbid"`)이
        먼저 막아야 하고, 그 둘이 갈리지 않게 묶는 그물을 테스트가 진다.

        아무 키도 안 온 요청의 거부는 여기가 아니라 유즈케이스가 진다 — **대상 행을 잠그기
        전**에 400 이 나가야 구 순서가 보존된다. "매장에 활성 owner 가 남는가"도 여기가
        아니다 — 다른 소속 전체를 봐야 아는 규칙이라 U 의 저장 시점 불변식이 센다.

        Args:
            now: 전이 시각. 벽시계를 여기서 읽지 않는다(clock 규약 §3).
            store_role: 옮길 역할. 안 보내면 안 바꾼다. **비울 수 없다** — 소속에는 비울 수
                있는 필드가 없어 회원의 `phone` 같은 explicit-null 갈래가 없고, `None` 인
                키는 채널이 이미 422 로 막는다.
            status: `"active"`(되살리기) · `"archived"`(보관). 안 보내면 상태를 요청하지
                않은 것이고, 그래도 ①③이 역할 변경을 위해 임시로 오갈 수 있다.
        Raises:
            AppException: 각 전이의 거절 사유는 그 전이를 지는 메서드가 정한다.
        """
        wants_active = status is not NOT_SENT and MembershipStatus(status) is MembershipStatus.ACTIVE
        wants_archived = status is not NOT_SENT and MembershipStatus(status) is MembershipStatus.ARCHIVED
        # 요청 전 상태를 붙잡아 둔다 — ①이 임시로 되살리면 ③에서 `is_active()` 로는
        # "원래 보관이었나"를 더 이상 못 읽는다.
        was_archived = not self.is_active()
        role = StoreRole(store_role) if store_role is not NOT_SENT else None
        # 멱등 재전이는 전이 메서드에 닿기 전에 걸린다(위 NOTE).
        role_changes = role is not None and not self.has_role(role)

        # ① 되살리기가 먼저 — `change_role` 은 보관된 소속을 거부한다. 요청이 활성화일
        #    때뿐 아니라 **보관된 채 역할만 옮기는 요청**에서도 돌아야 한다. 후자는
        #    임시 되살리기이고 ③이 되돌린다.
        if was_archived and (wants_active or role_changes):
            self.reactivate(now=now)

        # ② 역할은 살아 있는 동안 옮긴다.
        if role is not None and role_changes:
            self.change_role(role, now=now)

        # ③ 보관은 마지막 — 여기서 비활성이 되면 위 ②가 이미 끝나 있다. 요청이 보관이거나,
        #    ①이 임시로 되살린 것(원래 보관 + 활성화 요청 아님)을 되돌리는 두 갈래다.
        #    임시 되살리기는 U 의 불변식(mutate 전/후 스냅샷)에 안 보이므로, 보관→보관
        #    요청이 재활성 게이트(`ensure_member_and_store_connectable`)를 건드리지 않는
        #    구 동작이 그대로 남는다.
        if self.is_active() and (wants_archived or (was_archived and not wants_active)):
            self.archive(now=now)

    def archive(self, *, now: datetime) -> None:
        """소속을 보관한다. 되돌릴 수 있다(`reactivate`).

        물리 삭제가 아니라 상태 전이다 — 소속 이력을 남겨야 하고, 재활성 경로가 그 행을
        다시 쓴다.

        Args:
            now: 전이 시각.
        Raises:
            AppException: 이미 보관됐으면 MembershipErrorCode.MEMBERSHIP_CONFLICT.
                같은 상태로 다시 가는 것은 전이가 아니다.
        """
        if self.status is MembershipStatus.ARCHIVED:
            raise AppException(MembershipErrorCode.MEMBERSHIP_CONFLICT)
        self.status = MembershipStatus.ARCHIVED
        self.updated_at = now

    def reactivate(self, *, now: datetime) -> None:
        """보관된 소속을 되살린다.

        회원·매장이 지금도 연결 가능한지는 여기서 보지 않는다 — 두 엔티티에 걸친 판정이라
        도메인 서비스가 이 전이 앞에서 건다.

        Args:
            now: 전이 시각.
        Raises:
            AppException: 이미 활성이면 MembershipErrorCode.MEMBERSHIP_CONFLICT.
        """
        if self.status is MembershipStatus.ACTIVE:
            raise AppException(MembershipErrorCode.MEMBERSHIP_CONFLICT)
        self.status = MembershipStatus.ACTIVE
        self.updated_at = now

    def change_role(self, role: StoreRole, *, now: datetime) -> None:
        """역할을 바꾼다.

        승격·강등을 가리지 않는다 — 역할에 위계가 없고, 방향으로 허용을 갈랐다면 두 경로의
        권한 검사가 갈렸을 것이다. 이 변경이 매장의 마지막 owner 를 없애는지는 다른 소속을
        세어야 알므로 도메인 서비스가 앞에서 판정한다.

        Args:
            role: 바꿀 역할.
            now: 전이 시각.
        Raises:
            AppException: 보관된 소속이거나 이미 그 역할이면
                MembershipErrorCode.MEMBERSHIP_CONFLICT. 살아 있지 않은 소속의 역할을
                고치는 것은 뜻이 없고, 같은 역할로 바꾸는 것은 변경이 아니다.
        """
        if not self.is_active() or self.has_role(role):
            raise AppException(MembershipErrorCode.MEMBERSHIP_CONFLICT)
        self.store_role = role
        self.updated_at = now
