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
    # 갈 수 없는 상태 전이(예: 보관 종료된 매장을 되살리기, 이미 그 상태로 다시 전이).
    # 판정은 Store 엔티티가 진다 — 상태가 어디로 갈 수 있는지는 매장 자신만 보면 안다.
    # (Member 의 MEMBER_STATUS_TRANSITION_FORBIDDEN 과 같은 자리·같은 이유의 코드다)
    STORE_STATUS_TRANSITION_FORBIDDEN = (
        HTTPStatus.CONFLICT,
        "매장 상태를 그 상태로 바꿀 수 없습니다",
    )
    # PROFILE_* 넷은 400 이다 — 은수 결정 2026-07-31: 같은 종류의 실패(사용자 입력이 값 규칙을
    # 어김)가 도메인마다 다른 상태코드로 나가던 것(AIRCON 400 / MEMBER·STORE 422)을 400 으로
    # 통일했다. FE 가 상태코드로 분기하면 도메인마다 갈리기 때문이다. 코드 이름(응답 `code`
    # 값)은 그대로다 — 바뀐 것은 HTTP 상태코드뿐이다.
    #
    # 부분수정 요청이 아무것도 바꾸지 않는 경우(빈 payload·같은 값으로 덮기).
    STORE_PROFILE_NOT_CHANGED = (
        HTTPStatus.BAD_REQUEST,
        "변경할 매장 정보가 없습니다",
    )
    # 비울 수 없는 필드를 빈 값으로 만들려는 시도, 또는 값 자체가 유효 범위를 벗어난 경우.
    STORE_PROFILE_FIELD_EMPTY = (
        HTTPStatus.BAD_REQUEST,
        "매장 정보에 빈 값이나 잘못된 값을 넣을 수 없습니다",
    )
    # 사용자 입력 필드가 길이 상한을 넘은 경우. 상·하한은 Store 엔티티가 단일 소유한다.
    STORE_PROFILE_FIELD_TOO_LONG = (
        HTTPStatus.BAD_REQUEST,
        "매장 정보가 너무 깁니다",
    )
    # 빈 값은 아닌데 실질이 없는 입력(한 글자 상호 등). 빈 값은 …FIELD_EMPTY 가 맡는다.
    STORE_PROFILE_FIELD_TOO_SHORT = (
        HTTPStatus.BAD_REQUEST,
        "매장 정보가 너무 짧습니다",
    )
