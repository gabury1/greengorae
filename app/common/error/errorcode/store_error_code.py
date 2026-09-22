"""common · Exception — store 도메인(매장) 실패의 에러코드 카탈로그."""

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
    # PROFILE_* 넷은 400 이다 — 사용자 입력이 값 규칙을 어긴 실패는 도메인이 달라도 전부
    # 400 이다. FE 가 상태코드로 분기하는데 도메인마다 갈리면 같은 종류의 실패가 다르게
    # 처리된다. `DeviceErrorCode.AIRCON_PROFILE_*` · `MemberErrorCode.MEMBER_PROFILE_*` 과
    # 같은 자리·같은 값이다.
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
