from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DashboardErrorCode(BaseErrorCode):
    DASHBOARD_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Dashboard API 구현이 아직 연결되지 않았습니다")
    STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "매장을 찾을 수 없습니다")
    AIRCON_NOT_FOUND = (HTTPStatus.NOT_FOUND, "에어컨을 찾을 수 없습니다")
    HUB_NOT_FOUND = (HTTPStatus.NOT_FOUND, "허브를 찾을 수 없습니다")
    NODE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "노드를 찾을 수 없습니다")
    HUB_ALREADY_REGISTERED = (HTTPStatus.CONFLICT, "이미 매장에 등록된 허브입니다")
    HUB_NOT_UNREGISTERED = (HTTPStatus.NOT_FOUND, "미등록 허브 목록에 없는 허브입니다")
    NODE_ALREADY_PAIRED = (HTTPStatus.CONFLICT, "다른 에어컨에 이미 배정된 노드입니다")
    NODE_TYPE_MISMATCH = (HTTPStatus.BAD_REQUEST, "노드 타입이 일치하지 않습니다")
    NODE_NOT_IN_STORE = (HTTPStatus.BAD_REQUEST, "해당 매장 소속 노드가 아닙니다")
    PAIR_EMPTY_REQUEST = (HTTPStatus.BAD_REQUEST, "페어링할 노드가 없습니다")
