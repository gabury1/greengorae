"""회원 단건 조회 유스케이스.

목적: 대시보드가 회원 한 명의 상세(소속 목록 포함)를 얻는다.
핵심 책임: 결과 부재(None)를 도메인 에러코드로 승격해 상단 어댑터가 404로 번역하게 한다.
주의: 반환 타입은 회원+소속을 합친 조회 투영이지 Member 엔티티가 아니다. 쓰기가 걸리지 않는
      읽기라 엔티티를 거치지 않는다(Entity 부품 §3 — 가르는 축은 "쓰기가 걸리느냐").
주요 협력자: AdminMemberRepository(조회 위임 대상).
"""

from uuid import UUID

from app.common.error import AppException, MemberErrorCode
from app.core.ports.repositories.admin_repository import AdminMemberRepository


class GetMemberUsecase:
    def __init__(self, admin_member_repository: AdminMemberRepository):
        self.admin_member_repository = admin_member_repository

    def execute(self, member_id: UUID):
        member = self.admin_member_repository.get_member(member_id)
        # 포트가 None을 반환 = 미존재. 유스케이스가 도메인 에러코드로 승격한다.
        if member is None:
            raise AppException(MemberErrorCode.DASHBOARD_USER_NOT_FOUND)
        return member
