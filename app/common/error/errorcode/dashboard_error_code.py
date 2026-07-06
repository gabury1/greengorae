from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DashboardErrorCode(BaseErrorCode):
    DASHBOARD_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Dashboard API 구현이 아직 연결되지 않았습니다")
    DASHBOARD_STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "Dashboard 매장을 찾을 수 없습니다")
    DASHBOARD_AIRCON_NOT_FOUND = (HTTPStatus.NOT_FOUND, "Dashboard 에어컨 제어 대상을 찾을 수 없습니다")
    DASHBOARD_INVALID_PERIOD = (HTTPStatus.BAD_REQUEST, "지원하지 않는 Dashboard 조회 기간입니다")
    DASHBOARD_INVALID_CONTROL_PAYLOAD = (HTTPStatus.BAD_REQUEST, "유효하지 않은 Dashboard 제어 payload입니다")
    DASHBOARD_UNAUTHORIZED = (HTTPStatus.UNAUTHORIZED, "Dashboard 인증이 필요합니다")
    DASHBOARD_FORBIDDEN = (HTTPStatus.FORBIDDEN, "Dashboard 접근 권한이 없습니다")
    DASHBOARD_AUTH_NOT_CONFIGURED = (HTTPStatus.INTERNAL_SERVER_ERROR, "Dashboard 인증 설정이 없습니다")
    STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "매장을 찾을 수 없습니다")
    AIRCON_NOT_FOUND = (HTTPStatus.NOT_FOUND, "에어컨을 찾을 수 없습니다")
    HUB_NOT_FOUND = (HTTPStatus.NOT_FOUND, "허브를 찾을 수 없습니다")
    NODE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "노드를 찾을 수 없습니다")
    DASHBOARD_AIRCON_NAME_TAKEN = (HTTPStatus.CONFLICT, "이미 매장에서 사용 중인 에어컨 이름입니다")
    HUB_ALREADY_REGISTERED = (HTTPStatus.CONFLICT, "이미 매장에 등록된 허브입니다")
    STORE_OWNER_ALREADY_EXISTS = (HTTPStatus.CONFLICT, "이미 사장님이 연결된 매장입니다")
    STORE_NOT_CONNECTABLE = (HTTPStatus.CONFLICT, "연결 키를 발급할 수 없는 매장 상태입니다")
    INVITATION_RATE_LIMITED = (HTTPStatus.TOO_MANY_REQUESTS, "잠시 후 다시 연결 키를 발급해주세요")
    HUB_NOT_UNREGISTERED = (HTTPStatus.NOT_FOUND, "미등록 허브 목록에 없는 허브입니다")
    NODE_ALREADY_PAIRED = (HTTPStatus.CONFLICT, "다른 에어컨에 이미 배정된 노드입니다")
    NODE_TYPE_MISMATCH = (HTTPStatus.BAD_REQUEST, "노드 타입이 일치하지 않습니다")
    NODE_NOT_IN_STORE = (HTTPStatus.BAD_REQUEST, "해당 매장 소속 노드가 아닙니다")
    PAIR_EMPTY_REQUEST = (HTTPStatus.BAD_REQUEST, "페어링할 노드가 없습니다")
    OVERRIDE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "오버라이드를 찾을 수 없습니다")
    OVERRIDE_CONFLICT = (HTTPStatus.CONFLICT, "off 오버라이드 활성 중 probe 생성 불가")
    OVERRIDE_ALREADY_TERMINAL = (HTTPStatus.UNPROCESSABLE_ENTITY, "이미 완료 또는 취소된 오버라이드입니다")
    OVERRIDE_OUTSIDE_BUSINESS_HOURS = (HTTPStatus.UNPROCESSABLE_ENTITY, "영업 외 시간에는 setpoint 오버라이드를 생성할 수 없습니다")
    OVERRIDE_PROBING_IN_PROGRESS = (HTTPStatus.CONFLICT, "열분석(PROBING) 진행 중에는 setpoint 오버라이드를 생성할 수 없습니다")
