"""member 도메인(회원) 실패의 에러코드 카탈로그.

목적: 회원 CRUD와 회원 상태전이 판정 실패를 (HTTPStatus, 한글 메시지)
쌍으로 열거한다. 이 코드는 member 도메인이 소유하며, 어느 채널(대시보드/모바일)이
호출했는지와 무관하다 — 채널 이름이 붙은 에러코드를 저장소·도메인서비스가 던지면 안쪽이
바깥 채널의 어휘를 아는 셈이 되므로, 이 카탈로그로 모은다. HTTP로의 실제 번역은 여전히
인바운드 어댑터의 예외 핸들러 몫이다.

핵심 책임:
- 각 실패 상황을 (HTTPStatus, 한글 메시지) 쌍으로 한 곳에 열거해 단일 출처를 제공.

주요 협력자:
- app.common.error.error_code.BaseErrorCode — 에러코드 기반 클래스(값 구조·동작 계약).
- http.HTTPStatus — 각 실패의 표준 HTTP 상태 매핑.

여기 소유하는 실패의 성질: **회원 자신**의 존재·유일성·상태전이 불변식(회원 없음·이메일
중복·회원 상태전이·프로필 값 규칙·자기잠금) — 다른 채널이 같은 회원 업무를 해도 같은
실패를 낸다. 여기 두지 않는 둘:
- 매장 존재 판정(`STORE_NOT_FOUND`) — application/domain 여러 호출자가 공유하는 실패라
  `errorcode.store_error_code.StoreErrorCode` 하나로 모았다.
- 사람↔매장 **관계**(멤버십·연결 키)의 실패 — 2026-08-06 에
  `errorcode.membership_error_code.MembershipErrorCode` 로 갈랐다. 회원이 있느냐와 그 회원이
  이 매장의 무엇이냐는 다른 질문이고, 던지는 자리도 갈라져 있었다.

NOTE **2026-08-04 에 `DASHBOARD_` 접두를 걷었다**(은수 결정). 이 이름들은 응답 `code` 값
그 자체라(`error_handler.py` 가 enum 멤버 이름을 그대로 싣는다) 개명은 API 계약 변경이고,
그래서 오래 미뤄져 있었다. 걷은 근거 둘:

  ① **저장소·도메인서비스가 이 코드를 던진다.** 채널 이름이 붙어 있으면 안쪽이 바깥 채널의
     어휘를 아는 셈이다 — 이 카탈로그의 첫 줄이 이미 그렇게 적고 있었는데 이름만 남아 있었다.
  ② **접두사가 이미 한 번 버그를 냈다.** 대시보드 프론트의 매장 상세 페이지에
     *"BE 실코드는 `DASHBOARD_STORE_NOT_FOUND` — 접두사 차이를 흡수 (3-9 확정 버그 수정)"*
     라는 주석이 있다. 프론트는 `NOT_FOUND` 로 끝나는지만 보게 우회해 두었다.

프론트 의존 실측 — `greengorae-dashboard/src/lib/api/status.ts` 가 코드를 HTTP 상태로
옮기는데, 대부분 부분일치(`NOT_FOUND`·`CONFLICT`·`TAKEN`·`LAST_OWNER`·`OWNER_TRANSFER`)라
개명에도 살아남는다. **정확일치 둘만 함께 고쳤다** — `SELF_LOCKOUT_FORBIDDEN`(안 고치면 403
대신 500), `INVALID_MEMBER_PAYLOAD`(422 대신 400). wire 스냅샷에는 이 코드들이 없다.

⚠️ 위 프론트 실측은 2026-08-04 판이다. 그 뒤 `OWNER_TRANSFER_CONFLICT` 를 걷었으므로
`status.ts` 의 `OWNER_TRANSFER` 부분일치 분기는 이제 아무 코드도 안 받는다 — 이 레포에
그 프론트가 없어 여기서 고칠 수도, 잴 수도 없다. 대시보드 레포에서 `status.ts` 의
`OWNER_TRANSFER` 를 찾아 함께 걷어야 한다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class MemberErrorCode(BaseErrorCode):
    # 갈 수 없는 상태 전이(예: 이미 탈퇴한 회원을 정지, 활동 중인 회원을 정지해제).
    # 판정은 Member 엔티티가 진다 — 상태가 어디로 갈 수 있는지는 회원 자신만 보면 안다.
    MEMBER_STATUS_TRANSITION_FORBIDDEN = (
        HTTPStatus.CONFLICT,
        "지금 상태에서 할 수 없는 변경입니다",
    )
    # 대시보드 회원 생성 창구는 닫혀 있다(2026-07-28). 서비스는 회원을 만들어주지 않는다 —
    # 모바일 소셜 로그인(자가 가입)과 초대 코드 합류가 정식 경로다. 이 창구는 관리자 계정
    # seed 용으로만 쓰였는데, 그 설계가 정해지기 전까지 요청을 전부 거절한다.
    MEMBER_CREATE_NOT_IMPLEMENTED = (
        HTTPStatus.NOT_IMPLEMENTED,
        "회원 생성 기능은 아직 제공하지 않습니다",
    )
    # 회원 프로필 입력이 길이 범위를 벗어난 경우. 범위는 Member 엔티티가 단일 소유한다.
    # 채널 접두를 붙이지 않는다 — 모바일·대시보드 어느 경로로 들어와도 같은 규칙이다.
    # 400 인 이유 — 은수 결정 2026-07-31: 같은 종류의 실패(사용자 입력이 값 규칙을 어김)가
    # 도메인마다 다른 상태코드로 나가던 것(AIRCON 400 / MEMBER·STORE 422)을 400 으로 통일했다.
    # 코드 이름(응답 `code` 값)은 그대로다 — 바뀐 것은 HTTP 상태코드뿐이다.
    MEMBER_PROFILE_FIELD_TOO_LONG = (HTTPStatus.BAD_REQUEST, "회원 정보가 너무 깁니다")
    MEMBER_PROFILE_FIELD_TOO_SHORT = (HTTPStatus.BAD_REQUEST, "회원 정보가 너무 짧습니다")
    MEMBER_NOT_FOUND = (HTTPStatus.NOT_FOUND, "회원을 찾을 수 없습니다")
    MEMBER_EMAIL_TAKEN = (HTTPStatus.CONFLICT, "이미 사용 중인 회원 이메일입니다")
    INVALID_MEMBER_PAYLOAD = (HTTPStatus.UNPROCESSABLE_ENTITY, "유효하지 않은 회원 요청입니다")
    # NOTE 멤버십·연결 키 실패 6종(`MEMBERSHIP_NOT_FOUND`·`MEMBERSHIP_CONFLICT`·
    # `ACTIVE_MEMBERSHIP_ROLE_CONFLICT`·`LAST_OWNER_FORBIDDEN`·`STORE_NOT_CONNECTABLE`·
    # `INVITATION_RATE_LIMITED`)은 2026-08-06 에 `MembershipErrorCode` 로 옮겼다 —
    # 마지막 것은 어휘 통일로 `INVITE_RATE_LIMITED` 가 됐다(같은 것을 두 낱말로 부르고 있었다).
    #
    # 같은 판에 `OWNER_TRANSFER_CONFLICT`(409 "owner 이전을 완료할 수 없습니다")를 걷었다
    # (은수 결정). 던지는 자리도 테스트 참조도 0이었다 — owner 이전은 실제로는
    # `MembershipGrantService` 조립을 타고, 그 실패는 `ACTIVE_MEMBERSHIP_ROLE_CONFLICT` ·
    # `LAST_OWNER_FORBIDDEN` · `MEMBERSHIP_CONFLICT` 셋으로 이미 갈려 나간다. 점유자 0인
    # 이름을 남기면 다음 사람이 그것을 채우려다 계약을 조용히 바꾼다.
    # 관리자가 실수로 자신의 접근권을 끊어 잠기는(self-lockout) 것을 막는 안전장치.
    SELF_LOCKOUT_FORBIDDEN = (
        HTTPStatus.FORBIDDEN,
        "자기 자신의 Dashboard 관리자 접근을 끊을 수 없습니다",
    )
