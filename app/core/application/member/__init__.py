"""member 애플리케이션 유스케이스 패키지의 공개 인덱스.

목적: 회원(`members` 행 — 사람/계정) 자체를 다루는 유스케이스 클래스들을
`app.core.application.member` 한 곳에서 import 가능하게 모아주는 집약 지점.
핵심 책임: 하위 유스케이스 모듈들을 재수출하고 `__all__`로 공개 API를 고정한다.
경계: 사람만 다룬다. 사람↔매장 **관계**와 초대는 `application/membership/`,
합류(JoinStore)와 관리자 인증(VerifyDashboardAdmin)은 토큰·세션을 조율하므로
`application/auth/` 소관이다.
주요 협력자: 같은 레이어의 형제 유스케이스 모듈(admin_usecases).
이 파일 자체는 도메인·포트를 직접 다루지 않고, 각 유스케이스가 내부에서 그것을 조율한다.
"""

from app.core.application.member.admin_usecases import (
    CreateMemberUsecase,
    GetMemberUsecase,
    ListMembersUsecase,
    SuspendMemberUsecase,
    UpdateMemberUsecase,
)

# __all__: 이 패키지의 공개 계약. 여기 나열된 이름만 외부(주로 inbound 어댑터의
# 라우터/DI 배선)가 안정적으로 참조하도록 고정한다 — 재수출 표면의 명시적 화이트리스트.
__all__ = [
    "CreateMemberUsecase",
    "GetMemberUsecase",
    "ListMembersUsecase",
    "SuspendMemberUsecase",
    "UpdateMemberUsecase",
]
