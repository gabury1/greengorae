"""common · Exception — membership(사람↔매장 관계) 도메인 실패의 에러코드 카탈로그."""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class MembershipErrorCode(BaseErrorCode):
    # ── 연결 키(초대) ────────────────────────────────────────────────────────
    # 대조 실패는 전부 여기로 접는다 — 키가 없는 것과 형식이 틀린 것을 가르지 않는다.
    # 가르면 존재 여부가 응답으로 새어 키를 긁을 수 있다.
    INVITE_INVALID = (HTTPStatus.BAD_REQUEST, "유효하지 않은 초대코드입니다")
    INVITE_EXPIRED = (HTTPStatus.BAD_REQUEST, "만료된 초대코드입니다")
    INVITE_REVOKED = (HTTPStatus.BAD_REQUEST, "취소된 초대코드입니다")
    INVITE_ALREADY_USED = (HTTPStatus.CONFLICT, "이미 사용된 초대코드입니다")
    # 같은 매장 owner 연결 키를 쿨다운 안에 재발급 시도.
    INVITE_RATE_LIMITED = (HTTPStatus.TOO_MANY_REQUESTS, "잠시 후 다시 연결 키를 발급해주세요")
    # 매장 상태가 ACTIVE/ONBOARDING이 아니라 연결 키를 발급할 수 없음.
    STORE_NOT_CONNECTABLE = (HTTPStatus.CONFLICT, "연결 키를 발급할 수 없는 매장 상태입니다")

    # ── 멤버십 ───────────────────────────────────────────────────────────────
    MEMBERSHIP_NOT_FOUND = (HTTPStatus.NOT_FOUND, "멤버십을 찾을 수 없습니다")
    MEMBERSHIP_CONFLICT = (HTTPStatus.CONFLICT, "멤버십 상태 전이를 완료할 수 없습니다")
    # 활성 멤버십이 있는데 역할만 바꾸려 할 때: 중복 멤버십 생성 대신 수정/이전 경로로 유도.
    ACTIVE_MEMBERSHIP_ROLE_CONFLICT = (
        HTTPStatus.CONFLICT,
        "이미 활성 멤버십이 있습니다. 역할 변경은 멤버십 수정 또는 owner 이전을 사용하세요",
    )
    # 매장에 owner가 0명이 되는 상황 방지 — 마지막 owner 제거/강등 차단(불변식 보호).
    LAST_OWNER_FORBIDDEN = (
        HTTPStatus.CONFLICT,
        "매장의 마지막 owner는 제거하거나 강등할 수 없습니다",
    )
