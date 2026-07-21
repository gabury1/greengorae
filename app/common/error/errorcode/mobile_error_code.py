"""모바일 API 에러 코드 카탈로그.

목적: 모바일(앱) 대상 엔드포인트에서 발생하는 실패를 표준화된 (HTTP 상태 + 한국어 메시지)
쌍으로 열거해, 예외 처리·응답 변환 시 일관된 오류 표현을 제공한다.

핵심 책임:
- 각 실패 사유에 HTTP 상태 코드와 사용자 노출 메시지를 1:1로 고정.
- 미구현 스텁(MOBILE_NOT_IMPLEMENTED)부터 입력 검증 실패(피드백 타입/온도범위/영업시간/커서),
  리소스 부재(설정 없음)까지 모바일 도메인 오류 어휘를 한곳에 모음.

주요 협력자:
- BaseErrorCode: (status, message) 튜플 멤버에 코드/직렬화 동작을 부여하는 공통 기반 클래스.
- http.HTTPStatus: 상태 코드의 매직넘버화를 막는 표준 열거.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class MobileErrorCode(BaseErrorCode):
    # 501: 라우트는 존재하나 실제 처리 로직이 아직 미결선인 스텁 응답용 (개발 중 자리표시자).
    MOBILE_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Mobile API 구현이 아직 연결되지 않았습니다")
    # 이하 400군: 클라이언트 입력 계약 위반(허용값 밖의 타입/범위/시간/커서) → 요청 자체가 잘못됨.
    INVALID_MOBILE_FEEDBACK_TYPE = (HTTPStatus.BAD_REQUEST, "지원하지 않는 모바일 피드백 타입입니다")
    INVALID_MOBILE_TEMPERATURE_RANGE = (HTTPStatus.BAD_REQUEST, "유효하지 않은 모바일 목표 온도 범위입니다")
    INVALID_MOBILE_BUSINESS_HOURS = (HTTPStatus.BAD_REQUEST, "유효하지 않은 모바일 영업시간입니다")
    INVALID_MOBILE_RECENT_EVENTS_CURSOR = (
        HTTPStatus.BAD_REQUEST,
        "유효하지 않은 모바일 최근 이벤트 커서입니다",
    )
    # 404: 요청은 유효하나 대상 리소스(모바일 설정)가 부재 — 입력 오류(400)와 구분되는 상태.
    MOBILE_SETTINGS_NOT_FOUND = (HTTPStatus.NOT_FOUND, "모바일 설정을 찾을 수 없습니다")
