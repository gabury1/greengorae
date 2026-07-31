# 이 인증 값객체들은 domain/models/auth.py 로 승격됨(데이터=도메인, 포트=계약 원칙).
# 기존 소비자(`from app.core.ports.dto.auth import AuthMember` 등)가 그대로 동작하도록
# 여기서 재수출(re-export)만 한다. 신규 코드는 domain.models.auth.read_models 에서 직접 import 권장.
from app.core.domain.models.auth.read_models import (
    AuthInvitation as AuthInvitation,
    AuthMember as AuthMember,
    AuthMembership as AuthMembership,
    AuthMembershipContext as AuthMembershipContext,
    AuthRefreshToken as AuthRefreshToken,
    AuthStore as AuthStore,
    OAuthProvider as OAuthProvider,
    StoreInvitationIssued as StoreInvitationIssued,
    StoreInvitationRevoked as StoreInvitationRevoked,
)

# 닫힌 어휘(역할·상태)는 DTO 가 아니라 도메인 enum 이다. 정본에서 그대로 재수출한다.
from app.core.domain.models.member.enums.membership_status import (
    MembershipStatus as MembershipStatus,
)
from app.core.domain.models.member.enums.store_role import StoreRole as StoreRole
from app.core.domain.models.member.member import MemberStatus as MemberStatus
from app.core.domain.models.store.enums.store_status import StoreStatus as StoreStatus
