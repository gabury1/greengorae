"""common · Exception — store 도메인(매장) 실패의 에러코드 카탈로그.

여러 application usecase·domain service·저장소가 저마다 확정하는 "매장 없음", 그리고 매장
상태전이·프로필 값 규칙·저장된 스케줄 손상 같은 store 도메인의 업무 제약 실패를 (HTTPStatus,
한글 메시지) 쌍으로 모은다. 어느 채널이 호출했는지와 무관하다 — 채널 이름이 붙은 코드를
도메인·저장소가 던지면 안쪽이 바깥 채널의 어휘를 아는 셈이 된다. HTTP 로의 실제 번역은
인바운드 어댑터의 예외 핸들러 몫이다.

- **"매장 없음"은 `STORE_NOT_FOUND` 하나다.** 같은 404 를 채널마다 다른 이름으로 들면
  호출자가 어느 것을 던질지 매번 고르게 되고, 그 선택이 채널 지식이 된다.
- NOTE **멤버 이름이 곧 응답 `code` 값이다** — `error_handler.py` 가 enum 멤버 이름을 그대로
  싣는다. 다만 대시보드 FE 는 `greengorae-dashboard/src/lib/api/status.ts` 에서 `NOT_FOUND`
  로 끝나는지만 보는 **부분일치**라 접두 변화에는 안 깨진다(실측). 정확일치 분기가 새로
  생기면 그 전제가 무너지므로 개명 전에 다시 떠야 한다.
- 채널 접두(`DASHBOARD_`)가 남은 자리가 하나 있다. 그 멤버의 주석에 근거를 적어 뒀다.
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
