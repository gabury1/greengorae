# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Ports · 계약   [폴더: ports]
# 왜 이 레이어인가: 대시보드 관리자 인증에 도메인/유스케이스가 필요로 하는 두 개의
#   경계 계약을 Protocol로 '정의만' 한다 — 토큰 검증(DashboardTokenVerifier)과
#   관리자 조회/바인딩(DashboardAdminRepository). 구현은 하나도 없고, OAuth 제공자·DB
#   같은 인프라를 전혀 모른다. 딸린 dataclass는 이 계약이 주고받는 값객체(계약의 DTO)다.
#   구현을 뒤로 밀어내는 의존성 역전의 축이므로 Ports.
# 의존 규칙: ports는 순수 계약 — 표준 라이브러리만. adapters·application·fastapi·
#   sqlalchemy·OAuth SDK 등 바깥/구체 어느 것도 import 금지.
# 경계 점검: ✅ import가 dataclasses·typing(표준 라이브러리)뿐이고, 선언된 것은
#   frozen dataclass 값객체와 메서드 본문이 ...(ellipsis)인 Protocol 계약뿐 — 구현·I/O 0.
# ═══════════════════════════════════════════════════════
"""대시보드 관리자 인증의 경계 계약(포트) 정의.

핵심 책임:
- DashboardTokenClaims / DashboardAdminSession: 인증 흐름이 주고받는 불변 값객체.
- DashboardTokenVerifier: access token → 검증된 클레임으로 바꾸는 검증 포트 계약.
- DashboardAdminRepository: OAuth subject/email로 활성 관리자를 조회·바인딩하는 저장소 계약.

주요 협력자: 이 포트들을 '조율'하는 application 유스케이스(로그인 처리 등)와,
이 Protocol을 실제 OAuth 검증기·DB 저장소로 '구현'하는 outbound 어댑터.
이 파일 자신은 어느 쪽 구현도 알지 못한다(의존성 역전).
"""

from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True)
class DashboardTokenClaims:
    oauth_subject: str
    email: str
    email_verified: bool


@dataclass(frozen=True)
class DashboardAdminSession:
    member_id: str
    email: str


class DashboardTokenVerifier(Protocol):
    def verify(self, access_token: str) -> DashboardTokenClaims: ...


class DashboardAdminRepository(Protocol):
    # 이미 subject가 바인딩된 활성 관리자 조회 — 재방문 로그인의 정상 경로.
    def find_active_dashboard_admin_by_subject(
        self,
        oauth_provider: str,
        oauth_subject: str,
    ) -> DashboardAdminSession | None: ...

    # email로 초대된 pending 관리자를 처음 로그인 시 subject에 묶는다 — 최초 가입 경로.
    def bind_pending_dashboard_admin_by_email(
        self,
        oauth_provider: str,
        email: str,
        oauth_subject: str,
    ) -> DashboardAdminSession | None: ...

    def find_any_active_dashboard_admin(self) -> DashboardAdminSession | None:
        """dev 모드용 — 아무 활성 platform admin 1명 (seed된 admin)."""
        # 실제 OAuth 없이 개발할 때 인증을 우회하기 위한 계약 (구현이 dev에서만 쓰도록).
        ...
