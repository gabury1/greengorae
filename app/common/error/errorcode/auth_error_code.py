# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅 (에러 카탈로그)   [폴더: error/errorcode]
# 왜 이 레이어인가: 인증/인가 도메인의 실패 상황을 (HTTP status, 사용자 메시지)
#   쌍의 열거형으로 '정의'만 하는 에러 코드 사전이다. 비즈니스 판정도, 조율도,
#   I/O도 없다. 어댑터(예외→HTTP 응답 변환)·유스케이스·도메인 서비스가
#   공통으로 참조하는 실패 어휘라, 특정 레이어가 아니라 레이어를 횡단한다.
# 의존 규칙: 크로스커팅은 순수 상수/열거만 — 어떤 레이어에도 안기지 않고,
#   자신은 표준 라이브러리(http)와 같은 common 기반(BaseErrorCode)에만 의존.
# 경계 점검: ✅ import는 표준 http.HTTPStatus와 형제 common 모듈
#   (app.common.error.error_code.BaseErrorCode)뿐 — adapters/ports/domain/
#   application을 전혀 참조하지 않아, 누구나 안전하게 끌어다 쓰는 잎(leaf) 모듈.
# ═══════════════════════════════════════════════════════
"""인증/인가(auth) 실패 상황을 표준화한 에러 코드 카탈로그.

핵심 책임:
- 각 실패 케이스를 (HTTPStatus, 한국어 사용자 메시지) 튜플로 고정해,
  응답 상태·문구가 코드 전반에서 일관되도록 단일 출처(single source)를 제공.
- API 키/토큰/소셜 provider/멤버십/초대코드/refresh token 등 auth 흐름 전반의
  거절 사유를 하나의 열거형에 모아 둠.

주요 협력자:
- BaseErrorCode: 이름·상태·메시지를 담는 공통 에러 코드 기반 클래스(상속).
- http.HTTPStatus: 응답 상태코드 상수 출처.
- 인바운드 어댑터의 예외 핸들러가 이 코드를 HTTP 에러 응답으로 번역해 소비.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class AuthErrorCode(BaseErrorCode):
    # 상태코드는 실패의 성격을 담는다: 인증 실패=401, 권한 없음=403,
    # 상태 충돌(이미 존재/사용됨)=409, 잘못된 요청=400. 소비 어댑터가
    # 이 값을 그대로 HTTP 응답에 실어 클라이언트 처리 분기를 가능케 함.
    INVALID_API_KEY = (HTTPStatus.UNAUTHORIZED, "유효하지 않은 API 키입니다")
    AUTH_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Auth 구현이 아직 연결되지 않았습니다")
    # 501이 아닌 404: 개발용 토큰 발급 API를 "존재하지 않는 것처럼" 숨겨
    # 운영 환경에서 비활성 엔드포인트의 노출을 막기 위함.
    AUTH_DEV_TOKEN_DISABLED = (HTTPStatus.NOT_FOUND, "개발용 토큰 발급 API가 비활성화되어 있습니다")
    AUTH_TOKEN_MISSING = (HTTPStatus.UNAUTHORIZED, "인증 토큰이 필요합니다")
    AUTH_TOKEN_INVALID = (HTTPStatus.UNAUTHORIZED, "유효하지 않은 인증 토큰입니다")
    AUTH_TOKEN_EXPIRED = (HTTPStatus.UNAUTHORIZED, "인증 토큰이 만료되었습니다")
    AUTH_PROVIDER_UNSUPPORTED = (HTTPStatus.BAD_REQUEST, "지원하지 않는 소셜 로그인 provider입니다")
    PROVIDER_CREDENTIAL_INVALID = (HTTPStatus.UNAUTHORIZED, "소셜 로그인 인증 정보 검증에 실패했습니다")
    AUTH_MEMBER_NOT_ALLOWED = (HTTPStatus.FORBIDDEN, "사용할 수 없는 회원입니다")
    AUTH_MEMBER_ALREADY_HAS_STORE = (HTTPStatus.CONFLICT, "이미 연결된 매장이 있습니다")
    AUTH_MEMBERSHIP_NOT_FOUND = (HTTPStatus.FORBIDDEN, "활성 매장 멤버십을 찾을 수 없습니다")
    AUTH_STORE_NOT_ACTIVE = (HTTPStatus.FORBIDDEN, "활성 매장이 아닙니다")
    AUTH_INVITE_INVALID = (HTTPStatus.BAD_REQUEST, "유효하지 않은 초대코드입니다")
    AUTH_INVITE_EXPIRED = (HTTPStatus.BAD_REQUEST, "만료된 초대코드입니다")
    AUTH_INVITE_REVOKED = (HTTPStatus.BAD_REQUEST, "취소된 초대코드입니다")
    AUTH_INVITE_ALREADY_USED = (HTTPStatus.CONFLICT, "이미 사용된 초대코드입니다")
    AUTH_REFRESH_TOKEN_REVOKED = (HTTPStatus.UNAUTHORIZED, "폐기된 refresh token입니다")
    # 클라이언트 잘못이 아닌 서버 측 설정 미비(예: 서명 키·provider 시크릿 누락)라 500.
    AUTH_CONFIG_NOT_READY = (HTTPStatus.INTERNAL_SERVER_ERROR, "Auth 설정이 완료되지 않았습니다")
