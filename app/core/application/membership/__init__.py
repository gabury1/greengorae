"""membership 애플리케이션 유스케이스 패키지의 공개 인덱스.

목적: 사람↔매장 **관계**를 다루는 유스케이스 클래스들을
      `app.core.application.membership` 한 곳에서 import 가능하게 모아주는 집약 지점.
핵심 책임: 하위 유스케이스 모듈들을 재수출하고 `__all__`로 공개 API를 고정한다.
경계: 관계 자체(생성·수정·보관·소유이관)와 그 관계를 새로 여는 티켓(초대 발급·폐기)을 함께 둔다.
      사람(`members` 행) 자체는 `application/member/`, 초대를 소비해 로그인까지 여는
      합류(JoinStore)는 토큰·세션을 조율하므로 `application/auth/` 소관이다.
주요 협력자: 같은 레이어의 형제 유스케이스 모듈들(유스케이스 하나에 파일 하나 —
`application/member/` 와 같은 규율). 전에는 다섯이 `admin_membership_usecases` 한 파일에
있었는데 `admin_` 은 **대시보드 채널 이름**이었다 — 모바일이 같은 관계를 만지는 순간
그 이름이 거짓이 된다. 쓰기 결과를 화면 계약으로 옮기는 두 걸음은 `read_membership` 이
공유하고, PATCH 본문을 전이로 푸는 갈래는 엔티티(`Membership.change`)가 진다.
이 파일 자체는 도메인·포트를 직접 다루지 않고, 각 유스케이스가 내부에서 그것을 조율한다.
"""

from app.core.application.membership.archive_membership_usecase import ArchiveMembershipUsecase
from app.core.application.membership.create_membership_usecase import CreateMembershipUsecase
from app.core.application.membership.create_store_invitation_usecase import CreateStoreInvitationUsecase
from app.core.application.membership.list_memberships_usecase import ListMembershipsUsecase
from app.core.application.membership.redeem_store_invitation_usecase import RedeemStoreInvitationUsecase
from app.core.application.membership.revoke_store_invitation_usecase import RevokeStoreInvitationUsecase
from app.core.application.membership.transfer_store_owner_usecase import TransferStoreOwnerUsecase
from app.core.application.membership.update_membership_usecase import UpdateMembershipUsecase

# __all__: 이 패키지의 공개 계약. 여기 나열된 이름만 외부(주로 inbound 어댑터의
# 라우터/DI 배선)가 안정적으로 참조하도록 고정한다 — 재수출 표면의 명시적 화이트리스트.
__all__ = [
    "ArchiveMembershipUsecase",
    "CreateMembershipUsecase",
    "CreateStoreInvitationUsecase",
    "ListMembershipsUsecase",
    "RedeemStoreInvitationUsecase",
    "RevokeStoreInvitationUsecase",
    "TransferStoreOwnerUsecase",
    "UpdateMembershipUsecase",
]
