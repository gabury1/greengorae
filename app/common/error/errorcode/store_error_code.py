"""매장(Store) 관련 실패의 에러코드 카탈로그.

목적: 매장 존재를 스스로 확정하는 여러 application usecase·domain service·저장소가 공유하는
"매장 없음" 실패, 그리고 매장 단위 조회 기능(절감 추정 등)의 업무 제약 실패를 던지는
코드를 한 곳에 둔다. 채널 이름이 붙은 에러코드를 도메인/애플리케이션/저장소 계층이
던지면 안쪽이 바깥 채널의 어휘를 아는 셈이 되므로, 이 카탈로그가 store 도메인이 소유하는
실패를 모은다.

핵심 책임:
- 매장 부재·조회 제약을 (HTTPStatus, 한글 메시지) 쌍으로 고정해, application/domain
  호출자들이 같은 실패를 같은 코드로 던지게 한다.

주요 협력자:
- app.common.error.error_code.BaseErrorCode — 에러코드 기반 클래스(값 구조·동작 계약).
- http.HTTPStatus — 각 실패의 표준 HTTP 상태 매핑.

`STORE_NOT_FOUND`와 `DASHBOARD_STORE_NOT_FOUND`는 같은 404 "매장 없음"을 가리키지만 이름이
다른 별개 코드다 — 둘 다 이 카탈로그가 소유하지만 하나로 합치지 않는다. 이름이 곧 응답
`code` 값(error_handler.py가 enum 멤버 이름을 그대로 싣는다)이라, 이름을 바꾸거나 합치면
그 순간 API 계약이 깨진다. 접두를 걷어 하나로 합칠지는 별도 결정 사안(은수 판단 대기)이다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class StoreErrorCode(BaseErrorCode):
    STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "매장을 찾을 수 없습니다")
    DASHBOARD_STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "Dashboard 매장을 찾을 수 없습니다")
    DASHBOARD_INVALID_PERIOD = (HTTPStatus.BAD_REQUEST, "지원하지 않는 Dashboard 조회 기간입니다")
