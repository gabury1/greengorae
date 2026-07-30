"""ops(작업서) 도메인 에러 카탈로그.

목적: 작업서(설치 오더) 조작 중 발생하는 실패를 단일 출처로 열거한다.
핵심책임: 각 실패를 (HTTPStatus, 한국어 메시지) 쌍으로 고정한다.

전에는 `DashboardErrorCode` 에 있었다 — "소비자가 dashboard usecase 하나뿐이라서"가
그 이유였는데(그 파일 docstring 참조), `WorkOrder` 엔티티가 이 실패를 직접 던지게
되면서 소비자가 도메인 자신으로 늘었다. `test_channel_catalog_isolation` 이
domain/persistence 가 채널 카탈로그를 import 하는 것을 막으므로 여기로 옮긴다.

멤버 이름은 그대로 유지했다 — 이름이 응답 `code` 값이라(error_handler.py가 enum
멤버 이름을 그대로 싣는다) 바꾸면 API 계약이 깨진다. 소유(어느 클래스가 갖는가)를
옮기는 것과 이름을 바꾸는 것은 다르다(`DeviceErrorCode` 의 `DASHBOARD_*` 흡수와
같은 선례).
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class OpsErrorCode(BaseErrorCode):
    WORK_ORDER_NOT_FOUND = (HTTPStatus.NOT_FOUND, "설치 작업을 찾을 수 없습니다")
    WORK_ORDER_ALREADY_CLOSED = (HTTPStatus.CONFLICT, "이미 완료 또는 취소된 설치 작업입니다")
    WORK_ORDER_EMPTY_DEVICES = (HTTPStatus.UNPROCESSABLE_ENTITY, "설치할 장치가 없습니다")
    WORK_ORDER_DEVICE_NOT_IN_STORE = (HTTPStatus.UNPROCESSABLE_ENTITY, "해당 매장 소속이 아닌 장치입니다")
    # 설치자 이름·전화번호·메모 값 규칙. 저장 제약(`ck_work_orders_installer_name` 등)과 짝.
    WORK_ORDER_FIELD_INVALID = (HTTPStatus.BAD_REQUEST, "설치 작업 정보가 유효하지 않습니다")
