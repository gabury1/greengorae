"""요청(PATCH 본문)을 회원 엔티티의 행위로 옮기는 자리.

**왜 여기인가.** 저장소가 `fields: dict` 를 받던 시절엔 이 매핑이 어댑터 안에 있었다. 정본
U 슬롯이 `mutate: Callable[[Member], None]` 을 받게 되면서 그 자리가 사라지는데, 매핑 자체는
없앨 수 없다 — 어딘가는 "요청의 `status` 키가 엔티티의 어느 전이인가"를 알아야 한다.
그 앎은 **채널(HTTP PATCH 본문)에 붙은 지식**이라 저장소가 아니라 응용 층 몫이다.

무엇이 옳은지는 여전히 엔티티가 판정한다 — 여기는 "어느 메서드를 부를까"만 정하고, 갈 수
없는 전이는 그 메서드가 거부한다. 전에는 화이트리스트로 컬럼을 걸러 그대로 UPDATE 했고,
그 탓에 `status="active"` 를 넣으면 `withdrawn_at` 이 지워져 **탈퇴가 되돌려졌다**.
"""

from datetime import datetime
from typing import Callable

from app.common.error import AppException, MemberErrorCode
from app.core.domain.models.member.member import Member, MemberStatus


def member_mutation(fields: dict, *, now: datetime) -> Callable[[Member], None]:
    """PATCH 본문 → 엔티티 콜백.

    Args:
        fields: `model_dump(exclude_unset=True)` 로 만든 dict. **키의 존재 자체가
            "보냈다"의 증거다** — 값이 `None` 인지로 판정하지 않는다.
        now: 수정 시각. 벽시계를 여기서 읽지 않는다(clock 규약 §3).
    Returns:
        저장소 U 슬롯에 넘길 콜백. 아무 갈래도 안 서면 콜백이
        MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD 를 던진다 — **대상 행을 잠근 뒤**에
        발동해야 "없는 회원 + 알 수 없는 필드" 가 404 로 떨어지던 순서가 보존된다.
    """

    def mutate(member: Member) -> None:
        touched = False

        # 상태 — 전이 가능성은 엔티티가 판정한다(탈퇴는 편도, 같은 상태 재전이 금지).
        # NOTICE 매핑 없는 값은 **거절한다.** `else` 가 없던 시절엔 아무 전이도 안 부른 채
        # `touched = True` 로 넘어가, 예컨대 `status="withdrawn"`(엔티티엔 있으나 여기 갈래가
        # 없는 값)이 200 무변경으로 답했다 — 요청은 받아들여진 척하고 아무 일도 안 났다.
        # 오늘은 DTO 의 Literal 이 두 값만 통과시켜 도달 경로가 없지만, 그 Literal 은
        # `MemberStatus` 파생이 아니라 손으로 베낀 것이라 갈라질 수 있다.
        requested_status = fields.get("status")
        if requested_status is not None:
            if requested_status == MemberStatus.SUSPENDED:
                member.suspend(now=now)
            elif requested_status == MemberStatus.ACTIVE:
                member.reinstate(now=now)
            else:
                raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)
            touched = True

        # 권한 — 승격·회수는 프로필 수정이 아니라 별도 행위다.
        requested_admin = fields.get("is_platform_admin")
        if requested_admin is not None:
            if requested_admin:
                member.grant_platform_admin(now=now)
            else:
                member.revoke_platform_admin(now=now)
            touched = True

        # 프로필 — 이메일 유일성은 저장 시점 불변식이 진다(다른 회원을 봐야 아는 규칙이라
        # 트랜잭션 안이어야 한다). 여기는 값만 옮긴다.
        profile = {key: fields[key] for key in ("name", "email") if key in fields}
        if profile:
            # pending 계정이면 subject 도 엔티티가 함께 옮긴다(규약의 소유자가 도메인이다).
            member.change_profile(now=now, **profile)
            touched = True

        # 전화번호 — 비울 수 있어 엔티티가 메서드를 갈라 뒀다. 키가 왔는지로 판정하고
        # 값이 `None` 인지로는 판정하지 않는다: 여기서 `is not None` 으로 거르면
        # `{"phone": null}`(명시적 비우기)이 "안 보냈다"와 구별되지 않아, 지우기가
        # 거부도 반영도 아닌 조용한 no-op 이 된다. `exclude_unset` 으로 만든 dict 라
        # 키의 존재 자체가 "보냈다"의 증거다.
        if "phone" in fields:
            member.change_phone(fields["phone"], now=now)
            touched = True

        if not touched:
            raise AppException(MemberErrorCode.DASHBOARD_INVALID_USER_PAYLOAD)

    return mutate
