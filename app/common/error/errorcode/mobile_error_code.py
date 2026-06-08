from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class MobileErrorCode(BaseErrorCode):
    MOBILE_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Mobile API 구현이 아직 연결되지 않았습니다")
    INVALID_MOBILE_FEEDBACK_TYPE = (HTTPStatus.BAD_REQUEST, "지원하지 않는 모바일 피드백 타입입니다")
    INVALID_MOBILE_TEMPERATURE_RANGE = (HTTPStatus.BAD_REQUEST, "유효하지 않은 모바일 목표 온도 범위입니다")
    INVALID_MOBILE_BUSINESS_HOURS = (HTTPStatus.BAD_REQUEST, "유효하지 않은 모바일 영업시간입니다")
    INVALID_MOBILE_RECENT_EVENTS_CURSOR = (HTTPStatus.BAD_REQUEST, "유효하지 않은 모바일 최근 이벤트 커서입니다")
    MOBILE_SETTINGS_NOT_FOUND = (HTTPStatus.NOT_FOUND, "모바일 설정을 찾을 수 없습니다")
