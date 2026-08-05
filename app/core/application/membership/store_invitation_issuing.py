"""application · Helper — 소유자 연결 키 한 장을 세우는 조립.

선 초대를 걷고 새 행을 넣는 일을 엮는다. 두 유즈케이스가 나눠 쓴다 — 단독 발급
(`CreateStoreInvitationUsecase`)과 매장 생성에 딸린 발급(`CreateStoreUsecase`). 후자는 매장
INSERT 와 **한 트랜잭션**이어야 해서 경계를 자기가 쥐고, 그래서 경계를 안 여는 짝이 필요하다
(`membership_grants.grant` / `grant_in_transaction` 과 같은 모양이다).

- 조립하는 것: 선행 열린 초대 폐기(U 슬롯) + 새 초대 행(C 슬롯). 값은 엔티티 팩토리
  `StoreInvitation.issue` 가 세운다
- 규칙이 없다. "발급 가능한 매장인가"는 여기서 안 묻는다 — 그 판정
  (`ensure_store_invitable`)은 도메인 서비스가 지고 **부르는 것은 usecase 몫**이다
- 규칙을 부르지도 않는다. 해싱(`hash_invite_code`)도 여기가 아니다 — 부르는 쪽이 대조
  형태로 옮겨 `code_hash` 로 넘긴다. 규칙 호출이 이 뒤로 숨으면 usecase 만 읽어서는 어떤
  판정이 걸리는지 알 수 없다(`Helper.md` §2)
- 부작용: 인자로 받은 `StoreInvitationRepository` 로만 낸다
- 트랜잭션을 열지 않는다. 부르는 usecase 가 연 경계 안에서 조립만 한다
- NOTE 정책 상수 둘(`INVITE_ROLE`·`EXPIRES_IN`)이 여기 산다. 두 발급 경로가 같은 값을 써야
  하기 때문이다 — 한쪽만 바꾸면 같은 화면이 다른 만료를 준다.
"""

import secrets
from datetime import datetime, timedelta
from uuid import UUID

from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import StoreInvitation
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository

# Crockford Base32에서 헷갈리는 문자(I·L·O·U)와 0·1을 뺀 30자.
# 전화기로 받아치기 쉽고 대소문자/혼동 오타에 강하다.
_CONNECTION_KEY_ALPHABET = "ABCDEFGHJKMNPQRSTVWXYZ23456789"
_CONNECTION_KEY_LENGTH = 8

# owner 연결 키만 발급한다. 조립이 고정 상수로 못박아, 부르는 쪽이 임의 역할을 넘겨
# 다른 역할 초대를 만드는 실수를 원천 차단한다(`revoke` 쪽과 같은 규율).
INVITE_ROLE = StoreRole.OWNER
EXPIRES_IN = timedelta(days=7)


def generate_connection_key() -> str:
    """점주에게 전화로 불러 줄 평문 키를 만든다 — 저장은 이 값의 해시로 한다."""
    # secrets.choice = CSPRNG. 초대코드는 추측 시 매장 탈취로 이어지므로 random 대신 필수.
    return "".join(secrets.choice(_CONNECTION_KEY_ALPHABET) for _ in range(_CONNECTION_KEY_LENGTH))


def issue_owner_invitation_in_transaction(
    store_invitation_repository: StoreInvitationRepository,
    *,
    store_id: UUID,
    code_hash: str,
    created_by_member_id: UUID | None,
    now: datetime,
) -> StoreInvitation:
    """선 초대를 걷고 새 한 장을 넣는다 — **이미 열린 트랜잭션 안에서** 부른다.

    NOTE **경계를 안 연다.** 트랜잭션 밖에서 부르면 폐기 UPDATE 와 INSERT 가 각자 커밋해
    그 사이가 남에게 열린다. 부르는 쪽이 `UnitOfWork` 를 쥐고 있는지 확인해라.

    Args:
        store_invitation_repository: 폐기·발급을 낼 포트.
        store_id: 이 키가 붙을 매장.
        code_hash: 평문 키의 대조 형태. **해싱은 부르는 쪽이 한다**(규칙은 도메인 소유).
        created_by_member_id: 발급한 관리자. 시스템 경로면 없다.
        now: 폐기·발급·만료 산정이 같은 값을 쓰도록 한 번 읽어 넘긴 시각.
    Returns:
        저장된 초대 행. `expires_at` 은 C 슬롯이 되돌려준 값이다.
    Raises:
        AppException: 30초 쿨다운에 걸리면 어댑터가 429 를 던진다 — 층이 아니라 시계 때문에
            그 술어만 어댑터에 남았다(`_ensure_not_rate_limited`). 그 시점엔 아래 폐기가
            이미 발행돼 있지만, 예외가 부르는 쪽의 경계를 빠져나가며 롤백된다.
    """
    # 1 지금 그 (매장, 역할) 자리를 차지한 열린 초대를 걷는다. 부분 UNIQUE
    #   `uq_store_invitations_open_per_store_role` 상 0 아니면 1이다.
    #   NOTE **만료를 거르지 않는다** — 만료된 열린 행도 그 자리를 차지하고 있어서, 안 걷으면
    #   아래 INSERT 가 부분 UNIQUE 에 걸린다. 폐기(delete 엔드포인트)와 술어가 다른 자리이고,
    #   그 차이가 SQL 두 문장이 아니라 여기 한 줄로 산다.
    #   NOTE 이 읽기는 **잠그지 않는다.** 여기와 `update` 의 `FOR UPDATE` 사이에 그 키로
    #   합류가 커밋되면 잠긴 행은 이미 쓰인 행인데, 그때 폐기를 찍으면 안 된다 — 판정은
    #   엔티티가 진다(`StoreInvitation.revoke` 의 `is_open` 가드). 소비된 행은 이미 부분
    #   UNIQUE 슬롯을 비웠으므로 아래 INSERT 는 그대로 지나간다.
    for open_one in store_invitation_repository.find_all(
        store_id=store_id,
        invite_role=INVITE_ROLE,
        used_at=None,
        revoked_at=None,
    ):
        store_invitation_repository.update(open_one.id, lambda invitation: invitation.revoke(now=now))

    # 2 새 한 장. 만료 시각의 산정은 엔티티가 진다(판정 `is_expired` 와 같은 자리).
    #   NOTE 엔티티가 들고 온 `created_at`(앱 시계)은 **저장되지 않는다** — 쿨다운 술어가
    #   DB 시계와 비교하기 때문이다(어댑터 `.values()` 옆 주석 · clock 규약 §6).
    return store_invitation_repository.create(
        StoreInvitation.issue(
            store_id=store_id,
            code_hash=code_hash,
            role=INVITE_ROLE,
            now=now,
            ttl=EXPIRES_IN,
            created_by_member_id=created_by_member_id,
        )
    )
