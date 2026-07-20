#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Adapters · Outbound(driven)   [폴더: adapters/outbound/auth]
# 왜 이 레이어인가: DashboardTokenVerifier 포트를 실제로 '구현'하는 어댑터다.
#   다만 아직 정식 OAuth 검증 인프라가 없어, 토큰 검증 요청이 오면 항상
#   실패(NOT_CONFIGURED)를 던지는 널-오브젝트/자리표시 구현이다. 포트를 채워
#   안→바깥으로 나가는 문을 막아두는 역할이라 outbound 어댑터가 맞다.
# 의존 규칙: 어댑터는 안쪽(ports·domain·common)만 참조. 애플리케이션/도메인은
#   이 구체클래스를 몰라야 하고 오직 DashboardTokenVerifier 포트 타입으로만 받는다.
# 경계 점검: ✅ import는 app.common.error(크로스커팅)와 app.core.ports.dashboard_auth
#   (포트 계약)뿐 — fastapi·sqlalchemy·상위 application 역참조 없음. 포트를 명시
#   상속해 계약 안쪽만 바라본다.
#═══════════════════════════════════════════════════════
"""대시보드 토큰 검증 포트의 자리표시(널-오브젝트) 아웃바운드 구현.

목적: 정식 OAuth 검증기가 붙기 전까지 DashboardTokenVerifier 포트의 빈자리를
채워, DI 배선이 깨지지 않고 인증 시도가 명확한 에러로 거부되게 한다.
핵심책임: verify() 호출 시 항상 DASHBOARD_AUTH_NOT_CONFIGURED를 던져 "검증 수단
없음"을 표면화한다(조용한 통과 금지 — fail-closed).
주요 협력자: 포트 DashboardTokenVerifier / 값객체 DashboardTokenClaims(계약),
크로스커팅 AppException·DashboardErrorCode(에러 코드).
"""

from app.common.error import AppException, DashboardErrorCode
from app.core.ports.dashboard_auth import DashboardTokenClaims, DashboardTokenVerifier


# 포트를 명시 상속한다 — Protocol이라 의무는 아니지만, 구현체임을 코드에 드러내고
# 타입체커가 시그니처 불일치를 잡게 하는 팀 스타일 (회의 안건 2026-06-11).
class NotConfiguredDashboardTokenVerifier(DashboardTokenVerifier):
    """정식 OAuth 검증기(자체 구현 예정)가 오기 전까지의 자리표시 어댑터.

    토큰이 와도 검증할 수단이 없으므로 DASHBOARD_AUTH_NOT_CONFIGURED를 던진다.
    dev 모드(TEMPIO_ENABLE_DEV_DASHBOARD_AUTH)는 판정자 단계에서 이 검증기를
    거치지 않으므로 영향 없다.
    """

    def verify(self, access_token: str) -> DashboardTokenClaims:
        # fail-closed: 검증기 미구성 상태에서 토큰을 통과시키면 인증 우회가 되므로,
        # 반환값(Claims)을 만들지 않고 무조건 예외로 거부한다.
        raise AppException(DashboardErrorCode.DASHBOARD_AUTH_NOT_CONFIGURED)
