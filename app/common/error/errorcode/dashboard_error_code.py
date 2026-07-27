"""대시보드(greengorae-dashboard) 채널 전용 실패의 에러코드 카탈로그.

핵심 책임:
- 각 실패 상황을 (HTTPStatus, 한글 메시지) 쌍으로 한 곳에 열거해, 유스케이스나
  인바운드 어댑터가 예외를 던질 때 참조할 단일 출처(single source of truth)를 제공.
- BaseErrorCode를 상속해 공통 에러 표현/직렬화 규약을 그대로 따른다.

주요 협력자:
- app.common.error.error_code.BaseErrorCode — 에러코드 기반 클래스(값 구조·동작 계약).
- http.HTTPStatus — 각 에러의 표준 HTTP 상태 매핑.

여기 남은 코드는 잔류 기준이 둘이다(하나로 뭉뚱그리지 않는다):

1. 전송·인증·프로토콜 기준: `DASHBOARD_NOT_IMPLEMENTED`·`DASHBOARD_UNAUTHORIZED`·
   `DASHBOARD_FORBIDDEN`·`DASHBOARD_AUTH_NOT_CONFIGURED`는 이 채널의 전송/인증 계층
   문제라 다른 채널(mobile·device)이 같은 업무를 해도 같은 실패를 낼 일이 없다.
2. 단일 소비자 기준: `WORK_ORDER_*`는 그렇지 않다 — `WORK_ORDER_ALREADY_CLOSED`(상태전이
   불변식)·`WORK_ORDER_DEVICE_NOT_IN_STORE`(매장 소속 규칙)는 업무 규칙 실패이지 전송·
   인증 문제가 아니다. 그런데도 여기 남은 이유는, 작업서(설치 오더)에 엔티티·서비스가
   없어서가 아니라(`app/core/domain/models/ops/enums/work_order_status.py`의
   `WorkOrderStatus` 도메인 enum, `ports/contracts/work_order.py`,
   `ports/repositories/work_order_repository.py`, `orm/work_order.py`가 이미 있다) —
   이 실패들을 던지는 소비자가 dashboard_router/dashboard usecase 하나뿐이라서다. 도메인
   카탈로그(store_error_code.StoreErrorCode·device_error_code.DeviceErrorCode·
   member_error_code.MemberErrorCode)는 여러 채널이 공유하는 업무 규칙 실패를 담는
   곳이고, 소비자가 하나뿐인 실패까지 그리로 옮기면 "왜 여기 있지"를 되묻게 되는 분산이
   생긴다 — 소비자가 둘 이상으로 늘어나는 순간(예: mobile도 work order를 다루게 되면)
   재검토 대상이다.

멤버 이름은 응답 `code` 값 그 자체다(error_handler.py가 enum 멤버 이름을 그대로 싣는다) —
이름을 바꾸면 그 순간 API 계약이 깨진다. 소유(어느 클래스에 두는가)를 옮기는 것과 이름을
바꾸는 것은 다르다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DashboardErrorCode(BaseErrorCode):
    DASHBOARD_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Dashboard API 구현이 아직 연결되지 않았습니다")
    DASHBOARD_UNAUTHORIZED = (HTTPStatus.UNAUTHORIZED, "Dashboard 인증이 필요합니다")
    DASHBOARD_FORBIDDEN = (HTTPStatus.FORBIDDEN, "Dashboard 접근 권한이 없습니다")
    DASHBOARD_AUTH_NOT_CONFIGURED = (HTTPStatus.INTERNAL_SERVER_ERROR, "Dashboard 인증 설정이 없습니다")
    WORK_ORDER_NOT_FOUND = (HTTPStatus.NOT_FOUND, "설치 작업을 찾을 수 없습니다")
    WORK_ORDER_ALREADY_CLOSED = (HTTPStatus.CONFLICT, "이미 완료 또는 취소된 설치 작업입니다")
    WORK_ORDER_EMPTY_DEVICES = (HTTPStatus.UNPROCESSABLE_ENTITY, "설치할 장치가 없습니다")
    WORK_ORDER_DEVICE_NOT_IN_STORE = (HTTPStatus.UNPROCESSABLE_ENTITY, "해당 매장 소속이 아닌 장치입니다")
