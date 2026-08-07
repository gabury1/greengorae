"""common · Exception — 모바일(앱) 채널 전용 실패의 에러코드 카탈로그.

모바일 엔드포인트가 자기 입력 계약으로 거절하는 실패(온도범위·영업시간·커서)와 미구현
스텁, 설정 부재를 (HTTPStatus, 한국어 메시지) 쌍으로 모은다. HTTP 로의 실제 번역은
인바운드 어댑터의 예외 핸들러 몫이다.

- **채널 이름이 붙은 어휘다.** 도메인·저장소가 이 카탈로그를 던지면 안쪽이 바깥 채널을
  아는 셈이 된다 — 같은 업무를 대시보드도 하면 그 실패는 도메인 카탈로그로 간다.
- NOTE **멤버 이름이 곧 응답 `code` 값이다** — `error_handler.py` 가 enum 멤버 이름을 그대로
  싣는다. 개명은 API 계약 변경이다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class MobileErrorCode(BaseErrorCode):
    # 501: 라우트는 존재하나 실제 처리 로직이 아직 미결선인 스텁 응답용 (개발 중 자리표시자).
    MOBILE_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Mobile API 구현이 아직 연결되지 않았습니다")
    # 이하 400군: 클라이언트 입력 계약 위반(허용값 밖의 타입/범위/시간/커서) → 요청 자체가 잘못됨.
    INVALID_MOBILE_TEMPERATURE_RANGE = (HTTPStatus.BAD_REQUEST, "유효하지 않은 모바일 목표 온도 범위입니다")
    INVALID_MOBILE_BUSINESS_HOURS = (HTTPStatus.BAD_REQUEST, "유효하지 않은 모바일 영업시간입니다")
    INVALID_MOBILE_RECENT_EVENTS_CURSOR = (
        HTTPStatus.BAD_REQUEST,
        "유효하지 않은 모바일 최근 이벤트 커서입니다",
    )
    # 404: 요청은 유효하나 대상 리소스(모바일 설정)가 부재 — 입력 오류(400)와 구분되는 상태.
    MOBILE_SETTINGS_NOT_FOUND = (HTTPStatus.NOT_FOUND, "모바일 설정을 찾을 수 없습니다")
