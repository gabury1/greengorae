"""디바이스 도메인 에러 카탈로그.

목적: 허브/노드/디바이스 조작 중 발생하는 실패 상황을 단일 출처로 열거한다.
핵심책임: 각 실패를 (HTTPStatus, 한국어 메시지) 쌍으로 고정해, 던지는 쪽과
  HTTP로 변환하는 쪽이 같은 코드 이름을 공유하도록 한다.
주요 협력자: 상위 클래스 BaseErrorCode(공통 에러코드 골격)와 stdlib http.HTTPStatus.
  실제로 이 코드를 raise하는 유스케이스와, 응답으로 매핑하는 인바운드 어댑터가 소비자다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DeviceErrorCode(BaseErrorCode):
    HUB_NOT_FOUND = (HTTPStatus.NOT_FOUND, "허브를 찾을 수 없습니다")
    DEVICE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "디바이스를 찾을 수 없습니다")
    UNSUPPORTED_PROTOCOL = (HTTPStatus.BAD_REQUEST, "지원하지 않는 프로토콜입니다")
    # 400: 리포트 주기 값 자체가 허용 범위를 벗어난 클라이언트 입력 오류(서버 장애 아님)
    INTERVAL_OUT_OF_RANGE = (HTTPStatus.BAD_REQUEST, "리포트 주기가 허용 범위를 벗어났습니다")
    # 504: 허브가 살아있으나 시한 내 응답이 없음 — 게이트웨이(허브) 경유 타임아웃이라 500이 아닌 504
    HUB_TIMEOUT = (HTTPStatus.GATEWAY_TIMEOUT, "허브 응답 타임아웃")
    # 404: 노드-허브 매핑이 없는 경우. "미연결" 상태를 리소스 부재(404)로 표현
    NODE_NOT_CONNECTED = (HTTPStatus.NOT_FOUND, "허브에 연결된 노드가 아닙니다")
