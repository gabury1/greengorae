"""회원 상태를 거르는 SQL 조건의 단일 소유자.

"이 회원을 쓸 수 있나"(활성이고 탈퇴하지 않았나)는 `Member.is_usable()` 이 답한다. 그런데
**조회 단계에서 걸러야 하는 자리**는 엔티티를 세우기 전이라 그 메서드를 쓸 수 없다 — 살아 있는
회원만 긁어오는 WHERE 절이 필요하다.

그 조건이 어댑터 5파일 8곳에 손으로 적혀 있었다. 같은 판정이 파이썬(엔티티·도메인 서비스)과
SQL 양쪽에 흩어지면, 정책이 바뀔 때 한쪽만 고치는 사고가 난다 — 실제로 "한 회원 = 활성 매장
1곳"이 그렇게 11곳까지 번졌다(20260728_0001).

파이썬 판정과 SQL 조건을 **한 벌로 합칠 수는 없다.** 하나는 이미 세운 객체를 보고, 하나는
아직 읽지 않은 행을 거른다. 대신 각각의 소유자를 하나씩 두고, 둘이 같은 뜻이라는 걸 여기 적어
둔다 — 한쪽을 고치면 다른 쪽도 따라가야 한다.

    파이썬  Member.is_usable()          이미 세운 엔티티에게 묻는다
    SQL     usable_member(MemberRow)    아직 읽지 않은 행을 거른다
"""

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
