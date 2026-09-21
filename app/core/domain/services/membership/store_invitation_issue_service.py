"""domain · Service — 소유자 연결 키를 **다시 낼 때 무엇이 옳은가**."""

from datetime import datetime
from uuid import UUID

from app.core.domain.models.member.store_invitation import InviteCodeHash, StoreInvitation
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository


class StoreInvitationIssueService:
    def __init__(self, store_invitation_repository: StoreInvitationRepository):
        self.store_invitation_repository = store_invitation_repository

    def issue(
        self,
        *,
        store_id: UUID,
        code_hash: InviteCodeHash,
        created_by_member_id: UUID | None,
        now: datetime,
    ) -> StoreInvitation:
        """소유자 초대를 낸다. **열린 것이 있으면 먼저 폐기한다.**

        NOTE 이름에 "폐기"가 안 보이는 것이 의도다 — 부르는 쪽의 뜻은 언제나 "이 매장에
        쓸 수 있는 키를 하나 달라"이고, 열린 것을 어떻게 하는지는 **이 서비스가 지는
        규칙**이다(모듈 docstring 의 ㉠). 다만 그 대가로 **같은 매장에 두 번 부르면
        첫 키가 조용히 죽는다** — 그 사실은 이 줄이 진다.

        NOTE **경계를 안 연다.** 트랜잭션 밖에서 부르면 폐기 UPDATE 와 INSERT 가 각자
        커밋해 그 사이가 남에게 열린다. 부르는 쪽이 `UnitOfWork` 를 쥐고 있는지 확인해라.

        Args:
            store_id: 이 키가 붙을 매장.
            code_hash: 원본 키의 대조 형태. **원본을 만들고 해싱하는 것은 부르는 쪽이다.**
            created_by_member_id: 발급한 관리자. 시스템 경로면 없다.
            now: 폐기·발급·만료 산정이 같은 값을 쓰도록 한 번 읽어 넘긴 시각.
        Returns:
            저장된 새 초대. `expires_at` 은 C 슬롯이 되돌려준 값이다.
        Raises:
            AppException: 30초 쿨다운에 걸리면 어댑터가 429 를 던진다 — 층이 아니라 시계
                때문에 그 술어만 어댑터에 남았다(`_ensure_not_rate_limited`). 그 시점엔
                아래 폐기가 이미 발행돼 있지만, 예외가 부르는 쪽의 경계를 빠져나가며
                롤백된다.
        """
        # 1 지금 그 (매장, 역할) 자리를 차지한 열린 초대를 걷는다. 부분 UNIQUE 상
        #   0 아니면 1이다. **만료를 안 거르는 것이 위 §두 번째 결정이다.**
        #   NOTE 이 읽기는 **잠그지 않는다.** 여기와 `update` 의 `FOR UPDATE` 사이에 그
        #   키로 합류가 커밋되면 잠긴 행은 이미 쓰인 행인데, 그때 폐기를 찍으면 안 된다 —
        #   판정은 엔티티가 진다(`StoreInvitation.revoke` 의 `is_open` 가드). 소비된 행은
        #   이미 부분 UNIQUE 슬롯을 비웠으므로 아래 INSERT 는 그대로 지나간다.
        for open_one in self.store_invitation_repository.find_all(
            store_id=store_id,
            invite_role=StoreInvitation.ISSUABLE_ROLE,
            used_at=None,
            revoked_at=None,
        ):
            self.store_invitation_repository.update(
                open_one.id, lambda invitation: invitation.revoke(now=now)
            )

        # 2 새 한 장. 만료 시각의 산정은 엔티티가 진다(판정 `is_expired` 와 같은 자리).
        #   NOTE 엔티티가 들고 온 `created_at`(앱 시계)은 **저장되지 않는다** — 쿨다운
        #   술어가 DB 시계와 비교하기 때문이다(어댑터 `.values()` 옆 주석 · clock 규약 §6).
        return self.store_invitation_repository.create(
            StoreInvitation.issue(
                store_id=store_id,
                code_hash=code_hash,
                role=StoreInvitation.ISSUABLE_ROLE,
                now=now,
                created_by_member_id=created_by_member_id,
            )
        )
