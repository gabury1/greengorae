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

`DASHBOARD_STORE_NOT_FOUND`는 걷혔다(은수 결정 2026-08-04). 같은 404 "매장 없음"을
두 이름으로 들고 있던 것을 `STORE_NOT_FOUND` 하나로 합쳤다 — 안쪽 계층이 바깥 채널의
어휘를 아는 셈이라는 이 파일 서두의 근거가 그 코드 자신에게도 걸렸기 때문이다.

이름이 곧 응답 `code` 값이라(error_handler.py가 enum 멤버 이름을 그대로 싣는다) 개명은
계약 변경이다. 다만 **프론트는 이 개명에 안 깨진다** — `greengorae-dashboard/src/lib/api/
status.ts`가 `NOT_FOUND`로 끝나는지만 보는 부분일치이고(member 접두 제거 판의 실측),
접두사 차이를 흡수하려고 그렇게 우회해 둔 것이 애초에 이 접두가 낸 버그의 흔적이다.
wire 스냅샷 둘은 함께 갱신했다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class StoreErrorCode(BaseErrorCode):
    STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "매장을 찾을 수 없습니다")
    # NOTE 채널 접두가 남은 마지막 자리다. 점유자가 0이라(`grep -rn DASHBOARD_INVALID_PERIOD
    # app/ tests/` → 정의 한 줄뿐) 걷을지 살릴지가 접두 문제와 별개 판단이라 남겨 둔다.
    DASHBOARD_INVALID_PERIOD = (HTTPStatus.BAD_REQUEST, "지원하지 않는 Dashboard 조회 기간입니다")
    # 갈 수 없는 상태 전이(예: 보관 종료된 매장을 되살리기, 이미 그 상태로 다시 전이).
    # 판정은 Store 엔티티가 진다 — 상태가 어디로 갈 수 있는지는 매장 자신만 보면 안다.
    # (Member 의 MEMBER_STATUS_TRANSITION_FORBIDDEN 과 같은 자리·같은 이유의 코드다)
    # 저장된 `stores.schedule` JSONB 가 지금 값객체를 못 통과할 때. **500 을 409 로 바꾸는
    # 것이 전부이고 낫게 하지는 않는다** — 복구 경로는 아직 없다(08 문서 D2).
    # 409 인 이유: 요청이 틀린 게 아니라(400) 매장의 저장 상태가 요청과 충돌한다.
    # TODO(정본 통일) 복구 경로는 `business_hours ↔ stores.schedule.operating` 정본 통일
    #   PR 에서 함께 낸다(spec §14 비범위). 지금 만들면 곧 바뀔 구조 위에 짓는 것이라
    #   미뤘다 — 그 PR 의 마이그레이션이 옛 행을 훑는 순간이 곧 이 코드가 뜨는 순간이다.
    STORE_SCHEDULE_CORRUPTED = (
        HTTPStatus.CONFLICT,
        "매장 스케줄 데이터가 손상되어 있습니다",
    )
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
