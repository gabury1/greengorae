"""common · Exception — member 도메인(회원) 실패의 에러코드 카탈로그.

회원 CRUD와 회원 상태전이 판정의 실패를 (HTTPStatus, 한글 메시지) 쌍으로 열거한다. 이 코드는
member 도메인이 소유하며 어느 채널(대시보드·모바일)이 호출했는지와 무관하다 — 채널 이름이
붙은 에러코드를 저장소·도메인서비스가 던지면 안쪽이 바깥 채널의 어휘를 아는 셈이라, 채널
접두 없이 여기로 모은다. HTTP로의 실제 번역은 인바운드 어댑터의 예외 핸들러 몫이다.

- 여기 소유하는 것은 **회원 자신**의 존재·유일성·상태전이 불변식이다 — 회원 없음·이메일
  중복·회원 상태전이·프로필 값 규칙·자기잠금.
- 매장 존재 판정(`STORE_NOT_FOUND`)은 `errorcode.store_error_code.StoreErrorCode` 가 든다.
  application/domain 여러 호출자가 공유하는 실패라 한 곳으로 모았다.
- 사람↔매장 **관계**(멤버십·연결 키)의 실패는
  `errorcode.membership_error_code.MembershipErrorCode` 가 든다. 회원이 있느냐와 그 회원이
  이 매장의 무엇이냐는 다른 질문이고, 던지는 자리도 갈라져 있다.
- NOTE **프론트 의존 실측(2026-08-04)** — `greengorae-dashboard/src/lib/api/status.ts` 가
  코드를 HTTP 상태로 옮기는데 대부분 부분일치(`NOT_FOUND`·`CONFLICT`·`TAKEN`·`LAST_OWNER`·
  `OWNER_TRANSFER`)라 개명에도 살아남고, 정확일치로 걸리는 것은
  `SELF_LOCKOUT_FORBIDDEN`(어긋나면 403 대신 500)과 `INVALID_MEMBER_PAYLOAD`(422 대신 400)
  둘뿐이다. wire 스냅샷에는 이 코드들이 없다. 개명 전에 이 실측을 다시 떠야 한다.
- NOTE 그 실측 이후 `OWNER_TRANSFER_CONFLICT` 가 사라져 `status.ts` 의 `OWNER_TRANSFER`
  부분일치 분기는 이제 아무 코드도 안 받는다. 이 레포에 그 프론트가 없어 여기서 고칠 수도
  잴 수도 없다 — 대시보드 레포에서 함께 걷어야 한다.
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
    # 대시보드 회원 생성 창구는 닫혀 있다. 서비스는 회원을 만들어주지 않는다 — 모바일 소셜
    # 로그인(자가 가입)과 초대 코드 합류가 정식 경로다. 이 창구는 관리자 계정 seed 용으로만
    # 쓰였고, 그 설계가 정해지기 전까지 요청을 전부 거절한다.
    MEMBER_CREATE_NOT_IMPLEMENTED = (
        HTTPStatus.NOT_IMPLEMENTED,
        "회원 생성 기능은 아직 제공하지 않습니다",
    )
    # 회원 프로필 입력이 길이 범위를 벗어난 경우. 범위는 Member 엔티티가 단일 소유한다.
    # 채널 접두를 붙이지 않는다 — 모바일·대시보드 어느 경로로 들어와도 같은 규칙이다.
    # 400 인 이유: 사용자 입력이 값 규칙을 어긴 실패는 도메인이 달라도 전부 400 이다.
    # FE 가 상태코드로 분기하는데 도메인마다 갈리면 같은 종류의 실패가 다르게 처리된다.
    MEMBER_PROFILE_FIELD_TOO_LONG = (HTTPStatus.BAD_REQUEST, "회원 정보가 너무 깁니다")
    MEMBER_PROFILE_FIELD_TOO_SHORT = (HTTPStatus.BAD_REQUEST, "회원 정보가 너무 짧습니다")
    MEMBER_NOT_FOUND = (HTTPStatus.NOT_FOUND, "회원을 찾을 수 없습니다")
    MEMBER_EMAIL_TAKEN = (HTTPStatus.CONFLICT, "이미 사용 중인 회원 이메일입니다")
    INVALID_MEMBER_PAYLOAD = (HTTPStatus.UNPROCESSABLE_ENTITY, "유효하지 않은 회원 요청입니다")
    # 관리자가 실수로 자신의 접근권을 끊어 잠기는(self-lockout) 것을 막는 안전장치.
    SELF_LOCKOUT_FORBIDDEN = (
        HTTPStatus.FORBIDDEN,
        "자기 자신의 Dashboard 관리자 접근을 끊을 수 없습니다",
    )
