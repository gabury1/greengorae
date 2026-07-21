# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case (패키지 집약 인덱스)   [폴더: application/member]
# 왜 이 레이어인가: member 유스케이스 모듈들(초대 생성/철회, 매장 가입, 대시보드
#   유저·멤버십 CRUD, 소유권 이전, 관리자 검증)을 한 네임스페이스로 재수출하는
#   패키지 진입점이다. 자체 로직·I/O 없이 use case 클래스만 노출 → 이 파일의 역할은
#   "애플리케이션 유스케이스 계층의 공개 표면(façade)"이므로 Application·Use Case에 속한다.
# 의존 규칙: application → ports·domain 방향만 허용. 어댑터(HTTP/DB/MQTT)나
#   fastapi·sqlalchemy를 직접 import 금지.
# 경계 점검: ✅ import 대상이 전부 app.core.application.member.* (동일 레이어 형제 모듈)
#   뿐이라 바깥→안 화살표를 어기지 않는다. 어댑터/프레임워크 참조 없음.
# ═══════════════════════════════════════════════════════
"""member 애플리케이션 유스케이스 패키지의 공개 인덱스.

목적: 흩어진 member 유스케이스 클래스들을 `app.core.application.member`
한 곳에서 import 가능하게 모아주는 집약 지점.
핵심 책임: 하위 유스케이스 모듈들을 재수출하고 `__all__`로 공개 API를 고정한다.
주요 협력자: 같은 레이어의 형제 유스케이스 모듈들
(create_store_invitation_usecase, dashboard_user_usecases, join_store_usecase,
revoke_store_invitation_usecase, verify_dashboard_admin_usecase).
이 파일 자체는 도메인·포트를 직접 다루지 않고, 각 유스케이스가 내부에서 그것을 조율한다.
"""

from app.core.application.member.create_store_invitation_usecase import CreateStoreInvitationUsecase
from app.core.application.member.dashboard_user_usecases import (
    ArchiveDashboardMembershipUsecase,
    CreateDashboardMembershipUsecase,
    CreateDashboardUserUsecase,
    GetDashboardUserUsecase,
    ListDashboardMembershipsUsecase,
    ListDashboardUsersUsecase,
    SuspendDashboardUserUsecase,
    TransferStoreOwnerUsecase,
    UpdateDashboardMembershipUsecase,
    UpdateDashboardUserUsecase,
)
from app.core.application.member.join_store_usecase import JoinStoreUsecase
from app.core.application.member.revoke_store_invitation_usecase import RevokeStoreInvitationUsecase
from app.core.application.member.verify_dashboard_admin_usecase import VerifyDashboardAdminUsecase

# __all__: 이 패키지의 공개 계약. 여기 나열된 이름만 외부(주로 inbound 어댑터의
# 라우터/DI 배선)가 안정적으로 참조하도록 고정한다 — 재수출 표면의 명시적 화이트리스트.
__all__ = [
    "ArchiveDashboardMembershipUsecase",
    "CreateDashboardMembershipUsecase",
    "CreateDashboardUserUsecase",
    "CreateStoreInvitationUsecase",
    "GetDashboardUserUsecase",
    "JoinStoreUsecase",
    "ListDashboardMembershipsUsecase",
    "ListDashboardUsersUsecase",
    "RevokeStoreInvitationUsecase",
    "SuspendDashboardUserUsecase",
    "TransferStoreOwnerUsecase",
    "UpdateDashboardMembershipUsecase",
    "UpdateDashboardUserUsecase",
    "VerifyDashboardAdminUsecase",
]
