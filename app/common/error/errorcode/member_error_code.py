"""common · Exception — member 도메인(회원) 실패의 에러코드 카탈로그."""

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
