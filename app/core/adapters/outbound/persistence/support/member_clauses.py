"""회원 상태를 거르는 SQL 조건의 단일 소유자."""

from sqlalchemy import ColumnElement, and_

from app.core.domain.models.member.member import MemberStatus


def usable_member(member) -> ColumnElement[bool]:
    """살아 있는 회원만 남기는 WHERE 조건.

    `Member.is_usable()` 과 같은 뜻이다 — 상태가 활성이고 탈퇴 시각이 없다.

    Args:
        member: `MemberRow`, `aliased(MemberRow, ...)`, 또는 Core Table 의 `.c` 접근자처럼
            `status`·`withdrawn_at` 컬럼을 가진 무엇이든.
    """
    return and_(
        member.status == MemberStatus.ACTIVE.value,
        member.withdrawn_at.is_(None),
    )
