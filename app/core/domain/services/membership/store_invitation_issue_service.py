"""domain · Service — 소유자 연결 키를 **다시 낼 때 무엇이 옳은가**.

발급 한 번이 기존 초대를 어떻게 다루는지를 이 서비스가 정한다. 저장소는 그 결정을 모르고,
유즈케이스는 순서만 짠다.

**여기가 도메인인 이유** — 부분 UNIQUE(`uq_store_invitations_open_per_store_role`)는
*"열린 초대가 둘일 수 없다"* 까지만 말한다. 그 제약을 만족시키는 길은 둘이고, 어느 쪽을
고르는지가 업무 규칙이다:

  ㉠ 이미 열린 것을 폐기하고 새로 낸다      ← 우리가 고른 것
  ㉡ 이미 열린 것이 있으면 거절한다(409)

㉠은 "점주가 키를 잃어버리면 다시 불러 줄 수 있어야 한다"에서 나온다. 이 파일을 지우면
그 결정이 코드에서 사라진다 — 제약은 DB 에 남지만 *재발급이 덮어쓴다* 는 사실은 아무 데도
안 적힌 게 된다.

두 번째 결정도 여기 있다: **만료된 열린 행도 폐기 대상이다.** 만료는 "못 쓴다"이지
"자리를 비웠다"가 아니라서, 안 걷으면 새 INSERT 가 부분 UNIQUE 에 걸린다. 폐기
엔드포인트(`RevokeStoreInvitationUsecase`)는 반대로 만료된 것을 세지 않는다 — 그쪽은
"몇 장을 무효화했나"를 답해야 하기 때문이다. **두 술어가 다른 것이 뜻을 갖는다.**

**소속(membership) 갈래다.** 초대는 "누가 이 매장에 붙는가"를 정하는 수단이라 회원 한 명의
규칙이 아니다 — `ports/contracts` 와 `application` 이 이미 member/membership 을 가른 것과
같은 선이다(`ea9b6fc`).

- 포트를 주입받으므로 클래스다(`Service.md` §1). 저장이든 조회든 어댑터를 직접 모른다
- **트랜잭션을 열지 않는다**(§8). 매장 생성에 딸린 발급은 매장 INSERT 와 한 덩어리여야
  해서, 경계는 부르는 유즈케이스가 쥔다
- 원본 키를 만들지도 해싱하지도 않는다 — 그 규칙은 값객체 `InviteCode` 가 지고, 대조
  형태만 인자로 받는다. 원본을 한 번만 노출하는 일이 이 타입 밖에서 일어나기 때문이다
- **"이 매장이 초대를 낼 수 있는가"는 여기가 아니다.** 조건은 매장 어휘가 지고
  (`StoreStatus.is_connectable`), 매장을 읽어 그 조건을 묻고 `STORE_NOT_FOUND` /
  `STORE_NOT_CONNECTABLE` 을 던지는 것은 유즈케이스 몫이다
  (`application/membership/create_store_invitation_usecase.py` 의 `execute` (1))
"""

from datetime import datetime
from uuid import UUID

from app.core.domain.models.member.store_invitation import InviteCodeHash, StoreInvitation
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository


class StoreInvitationIssueService:
    def __init__(self, store_invitation_repository: StoreInvitationRepository):
        # 구체 DB 클래스가 아닌 포트 추상만 주입받아 의존성 역전을 유지.
        self._store_invitation_repository = store_invitation_repository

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
        for open_one in self._store_invitation_repository.find_all(
            store_id=store_id,
            invite_role=StoreInvitation.ISSUABLE_ROLE,
            used_at=None,
            revoked_at=None,
        ):
            self._store_invitation_repository.update(
                open_one.id, lambda invitation: invitation.revoke(now=now)
            )

        # 2 새 한 장. 만료 시각의 산정은 엔티티가 진다(판정 `is_expired` 와 같은 자리).
        #   NOTE 엔티티가 들고 온 `created_at`(앱 시계)은 **저장되지 않는다** — 쿨다운
        #   술어가 DB 시계와 비교하기 때문이다(어댑터 `.values()` 옆 주석 · clock 규약 §6).
        return self._store_invitation_repository.create(
            StoreInvitation.issue(
                store_id=store_id,
                code_hash=code_hash,
                role=StoreInvitation.ISSUABLE_ROLE,
                now=now,
                created_by_member_id=created_by_member_id,
            )
        )
