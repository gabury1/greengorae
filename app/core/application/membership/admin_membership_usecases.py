"""대시보드 멤버십(사람↔매장 관계) 관리 유스케이스 모음.

목적: 플랫폼 관리자 대시보드에서 매장 멤버십을 조회/생성/수정/보관/이관하는 개별
      유스케이스를 클래스 단위로 제공한다.
핵심 책임: 입력을 저장소 포트 호출로 조율하고, 결과 부재(None)를 도메인 에러코드로 승격한다.
           이 승격이 나르는 실패(회원·멤버십 부재)는 member 도메인이 소유하므로
           `AppException(MemberErrorCode.*)`를 이 계층이 직접 던진다(전용 도메인 예외 타입을
           거치지 않는다) — 저장소가 던지는 것과 같은 카탈로그라 번역 지점이 흩어지지 않는다.
           HTTP로의 실제 번역은 여전히 어댑터 경계(`app.common.error.error_handler`) 한 곳의
           몫이다(Exception 부품 §7).
경계: 사람↔매장 **관계**만 다룬다. 사람(계정) 자체는 `application/user/` 소관이고,
      그 관계를 새로 여는 티켓(초대)은 같은 패키지의 초대 유스케이스가 맡는다.
주요 협력자:
  - port  : AdminMembershipRepository (영속화 위임 대상)
  - port  : DashboardMembershipRole (역할 계약)
  - common: AppException / MemberErrorCode (레이어 횡단 에러 표현)
"""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.ports.contracts.member import DashboardMembershipRole
from app.core.ports.repositories.admin_repository import AdminMembershipRepository


class ListMembershipsUsecase:
    def __init__(self, admin_membership_repository: AdminMembershipRepository):
        self.admin_membership_repository = admin_membership_repository

    def execute(self, member_id: UUID):
        memberships = self.admin_membership_repository.list_memberships(member_id)
        # None = 회원 자체가 없음(빈 리스트와 구분). 빈 멤버십은 []로 정상 반환됨.
        if memberships is None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_NOT_FOUND)
        return memberships


class CreateMembershipUsecase:
    def __init__(self, admin_membership_repository: AdminMembershipRepository):
        self.admin_membership_repository = admin_membership_repository

    def execute(
        self,
        *,
        member_id: UUID,
        store_id: UUID,
        store_role: DashboardMembershipRole,
    ):
        # create_or_reactivate: 과거 아카이브된 멤버십이면 재활성, 없으면 신규 — 중복생성 방지는 포트 구현 몫.
        return self.admin_membership_repository.create_or_reactivate_membership(
            member_id=member_id,
            store_id=store_id,
            store_role=store_role,
        )


class UpdateMembershipUsecase:
    def __init__(self, admin_membership_repository: AdminMembershipRepository):
        self.admin_membership_repository = admin_membership_repository

    def execute(self, *, member_id: UUID, membership_id: UUID, fields: dict):
        membership = self.admin_membership_repository.update_membership(
            member_id=member_id,
            membership_id=membership_id,
            fields=fields,
        )
        if membership is None:
            raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
        return membership


class ArchiveMembershipUsecase:
    def __init__(self, admin_membership_repository: AdminMembershipRepository):
        self.admin_membership_repository = admin_membership_repository

    def execute(self, *, member_id: UUID, membership_id: UUID):
        membership = self.admin_membership_repository.archive_membership(
            member_id=member_id,
            membership_id=membership_id,
        )
        if membership is None:
            raise AppException(MemberErrorCode.DASHBOARD_MEMBERSHIP_NOT_FOUND)
        return membership


class TransferStoreOwnerUsecase:
    def __init__(self, admin_membership_repository: AdminMembershipRepository):
        self.admin_membership_repository = admin_membership_repository

    def execute(self, *, store_id: UUID, member_id: UUID):
        return self.admin_membership_repository.transfer_store_owner(store_id=store_id, member_id=member_id)
