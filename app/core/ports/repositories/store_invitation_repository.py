"""ports · Repository — 매장 연결 키 한 행의 생성·되찾기·전이 계약(정본).

저장 단위는 `store_invitations` 한 행이다. 열린 슬롯은 정본 4개(C `create` · R `find_by` ·
R `find_all` · U `update`)뿐이고 몸통은 비어 있다 — SQL 은 구현 어댑터
(`adapters/outbound/persistence/repositories/postgres_store_invitation_repository.py`)가 진다. 발급·폐기·
소비는 이 포트의 슬롯이 아니라 **슬롯 조합**이고, 그 조립과 트랜잭션 경계는 usecase 가
`UnitOfWork`(`ports/unit_of_work.py`)로 진다.

## 스키마가 계약의 절반을 진다

    UNIQUE  pk_store_invitations                     (id)
    UNIQUE  uq_store_invitations_code_hash           (code_hash)
    UNIQUE  uq_store_invitations_open_per_store_role (store_id, invite_role)
                                                     WHERE used_at IS NULL AND revoked_at IS NULL

다시 재는 명령: `psql "$TEMPIO_TEST_DATABASE_URL" -c "\\d store_invitations"`.

  · `code_hash` 에 **조건 없는** UNIQUE 가 있다 — 그래서 `find_by` 가 단건을 `| None` 로
    주장할 수 있다.
  · **열린 초대는 (매장, 역할)당 최대 1행이다**(부분 UNIQUE). 그래서 "지금 그 자리를
    차지한 초대 찾기"는 새 슬롯이 아니라 `find_all` 의 필터 조합
    (`used_at=None, revoked_at=None`)이고, 결과는 0 아니면 1이다.
  · 소비가 `memberships` 를 함께 쓴다. 그 묶음이 한 슬롯에 갇히는 이유는 테이블이 둘이라서가
    아니라 트랜잭션 경계가 필요해서이고, 그 경계는 `UnitOfWork` 가 진다.

## 주요 협력자 — 세 조립이 이 슬롯들을 어떻게 태우나

    발급(재발급 포함) — `application/membership/create_store_invitation_usecase.py`
        with uow:
            store = store_repository.find(store_id)     # 없으면 404, 상태는 아래 한 줄이 본다
            if not store.status.is_connectable: raise STORE_NOT_CONNECTABLE  # 조건은 enum
            open_ones = repo.find_all(store_id=…, invite_role=…, used_at=None, revoked_at=None)
            for open_one in open_ones:            # 부분 UNIQUE 상 0 또는 1
                repo.update(open_one.id, lambda i: i.revoke(now=now))
            repo.create(StoreInvitation.issue(…))   # 쿨다운 429 는 여기서 나온다

    폐기 — `application/membership/revoke_store_invitation_usecase.py`
        with uow:
            if not store_queries.exists(store_id): raise STORE_NOT_FOUND   # 404 계약
            open_ones = repo.find_all(store_id=…, invite_role=…, used_at=None, revoked_at=None)
            # 폐기는 만료된 것을 세지 않는다 — 그 판정은 엔티티에게 묻는다
            live = [i for i in open_ones if not i.is_expired(now)]
            for one in live:
                # 세는 값은 **잠근 뒤의 판정 결과**다(`StoreInvitation.is_open`).
                # `find_all` 은 잠그지 않으므로 여기까지 오는 사이에 소비될 수 있고,
                # 그때 `revoke` 는 no-op 이다 — `len(live)` 를 세면 거짓 보고가 된다.
                repo.update(one.id, lambda i: i.revoke(now=now))

    소비 — `application/membership/join_store_usecase.py`
        with uow:                                      # 경계는 유스케이스가 쥔다
            invitation = repo.find_by(code_hash=…)
            invitation.ensure_usable(now=now)          # 판정은 엔티티
            if not store.status.is_connectable: raise STORE_NOT_ACTIVE  # 조건은 enum
            if not member.is_usable(): raise MEMBER_NOT_ALLOWED         # 회원도 엔티티
            # 아래 콜백의 `use` 가 **잠긴 행 위에서** `ensure_usable` 을 다시 건다 —
            # 위 판정의 재판정이다.
            repo.update(invitation.id, lambda i: i.use(now=now))
            # 소속 부여 조립은 도메인 서비스가 진다. 그쪽은 경계를 안 여므로 이 블록
            # 안에서 그대로 부른다(열면 중첩 거절이다).
            membership_grant_service.grant(member_id=…, …)

NOTE **폐기 쓰기 경로는 하나다** — `update(revoke)` 뿐이다. 그것이 `revoked_at` 을 앱
시계로 찍을 수 있는 근거다(clock 규약 §6 판정 (c): "같은 컬럼을 다른 쓰기 경로가 계속
DB 시계로 찍지 않는다"). 두 번째 폐기 경로를 여는 변경은 그 판정을 되돌린다.

NOTE **판정을 슬롯 술어로 옮기지 마라.** `ensure_usable`(폐기·사용·만료 거절)은
`StoreInvitation` 것이다. SQL WHERE 로 한 벌 더 만들면 규칙이 두 곳으로 갈리고, 갈리면
시계까지 갈린다(엔티티는 앱 시계, WHERE 는 `func.now()`). 못 쓰는 이유마다 에러 코드가
다른 것도(`INVITE_REVOKED`·`…_ALREADY_USED`·`…_EXPIRED`) 술어로 거르면 사라진다.
"""

from typing import Callable, Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import InviteCodeHash, StoreInvitation
from app.core.ports.repositories.store_scope import UNSET, Unset


@runtime_checkable
class StoreInvitationRepository(Protocol):
    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def create(self, invitation: StoreInvitation) -> StoreInvitation:
        """연결 키 한 행을 만든다.

        "열린 초대 폐기 + INSERT" 중 앞엣것은 이 슬롯이 지지 않는다 — 부르는 쪽이
        `find_all`(열림 필터) → `update(revoke)` 로 하고, 두 문장을 한 트랜잭션에 두는
        것은 `UnitOfWork` 가 진다.

        NOTE **`created_at` 은 엔티티 값을 안 쓴다.** `server_default now()`(DB 시계)를 받는다 —
        30초 재발급 쿨다운 술어가 `created_at > now() - 30s` 로 **DB 시계끼리** 비교하기
        때문이다. `StoreInvitation.issue()` 가 앱 시계 값을 이미 채워 오므로, 엔티티 필드를
        그대로 옮기면 스팸 스로틀이 깨진다. 방향까지 실측돼 있다(2026-08-01 라이브 Postgres):
        앱 시계가 **뒤처지면** 30초를 못 채우고 새고, **앞서면** 30+Δ초 잡힌다.

        NOTE **쿨다운(30초)만은 구현이 진다.** 같은 매장 owner 키 연타 발급을 막는 술어가
        `created_at > now() - 30s` 로 **DB 시계끼리** 비교하는데, 그 컬럼은 방금 말한 대로
        어댑터가 일부러 안 쓰는 자리다. 판정을 부르는 쪽으로 올리면 앱 시계로 비교하게 되어
        skew 만큼 새거나 더 잡힌다. 층이 아니라 시계가 그 자리를 정한다.

        NOTE **동시 발급 경합도 같은 429 다.** 조율이 usecase 에 있고 그 앞의
        `StoreRepository.find` 는 잠그지 않는 R 슬롯이라, 같은 매장 동시 발급 둘이 쿨다운을
        나란히 통과해 뒤엣것이 `uq_store_invitations_open_per_store_role` 에서 죽는 경로가
        열려 있다. 그래서 구현이 그 제약 위반만 `INVITE_RATE_LIMITED` 로 번역해 계약을
        되돌린다. 매장 행 락으로 직렬화하는 길은 안 골랐다 — R 슬롯에 락 인자를 다는 포트
        계약 변경이고(`AirconRepository.delete` 의 같은 판단 · 은수 판단 대기), 대가로 매장
        단위 직렬화 비용이 돌아온다.

        Returns:
            INSERT 의 `RETURNING` 행으로 **재구성한** 초대(정본 C 규칙). 입력 엔티티가
            아니다 — 위 `created_at` 이 DB 값이라 그 차이가 실재하고, 발급자 귀속은
            구현이 FK 를 피해 `None` 으로 낮췄을 수 있다.
        Raises:
            AppException: 쿨다운 안이면 MembershipErrorCode.INVITE_RATE_LIMITED. 같은
                (매장, 역할)에 열린 초대가 남아 `uq_store_invitations_open_per_store_role`
                이 걸릴 때도 **같은 코드**다(위 NOTE). 부르는 쪽이 같은 트랜잭션에서
                `find_all`(열림 필터) → `update(revoke)` 를 먼저 하면 도달하지 않고, 남는
                경로는 동시 발급 경합뿐이다.
            IntegrityError: 그 밖의 제약 위반은 번역 없이 그대로 올라간다.
        """
        ...

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find_by(
        self, *, code_hash: InviteCodeHash, for_update: bool = False
    ) -> Optional[StoreInvitation]:
        """해시로 초대를 찾는다. 없으면 `None`.

        `uq_store_invitations_code_hash` 가 단건을 보장한다 — 그래서 `find_by` 다.

        NOTE **원본 키가 아니라 해시를 받는다.** 원본 → 해시 변환은 시크릿을 쥔 어댑터 몫이라
        포트가 원본을 받으면 그 지식이 계약에 샌다. 부르는 쪽은 해시를 넘긴다.

        NOTE **폐기·사용·만료된 초대도 그대로 돌려준다.** 술어로 거르지 않는다 —
        "쓸 수 있나"는 `StoreInvitation.ensure_usable(now)` 가 지는 도메인 판정이고,
        여기서 걸러 버리면 그 규칙이 SQL 에 두 벌째로 생긴다. 게다가 못 쓰는 이유마다
        에러 코드가 다른데(`INVITE_REVOKED`·`…_ALREADY_USED`·`…_EXPIRED`) 술어로
        거르면 그 구별이 사라져 전부 "없는 초대"가 된다.

        `for_update` — 세 축은 `StoreRepository.find`·`MembershipRepository.find_by` 와 같다:
          · **`True` 는 "고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧 그 행을
            고칠 자리라면 켠다. 끄고 읽으면 두 문장 사이에 남이 그 행을 바꿀 수 있다.
          · **`UnitOfWork` 안에서만 뜻이 있다.** 밖에서 켜면 읽기 세션이 그 자리에서
            끝나며 락이 풀려, 잠근 적 없는 것과 같아진다. 경계를 여는 것은 usecase 다.
          · **켜면 안 고칠 행도 커밋까지 잠근다.** 판정이 거짓으로 나 쓰기를 안 해도 락은
            남는다 — 읽고 끝낼 자리에는 켜지 마라.

        NOTE **기본값이 `False` 이고, 오늘 켜는 호출부는 없다.** 켜는 것은 호출부 판단이라
        여기서는 인자만 열어 둔다. 켜기 전에 물을 것 둘:
          · **매치하는 행이 없으면 이 락은 아무것도 안 잠근다.** 0행을 매치한
            `SELECT … FOR UPDATE` 는 같은 키의 INSERT 를 막지 못한다(2026-08-06 실 DB
            반증: A 가 없는 키를 `FOR UPDATE` 로 잡아도 B 의 같은 키 INSERT 가 0.00s 에
            통과했다 — 대조군은 5초 대기). 이 슬롯의 키에는 오늘 그 갈래를 타는 호출자가
            없다. 초대 행이 태어나는 자리는 `create` 뿐이고 그쪽은 `code_hash` 를 읽지
            않는다.
          · **소비 경로는 이 락 없이도 값이 안 깨진다.** 뒤따르는 `update` 가 자기 락
            술어(`id`)로 행을 **다시 읽어** 콜백을 먹이므로, 이 읽기가 낡아도 결과는 데이터
            파손이 아니라 엔티티 전이 거절이다(`ensure_usable` → `INVITE_ALREADY_USED` 등).
        """
        ...

    def find_all(
        self,
        *,
        store_id: UUID,
        invite_role: StoreRole | Unset = UNSET,
        used_at: None | Unset = UNSET,
        revoked_at: None | Unset = UNSET,
    ) -> list[StoreInvitation]:
        """그 매장의 초대를 준다. 선택 필터로 좁힌다.

        **3어휘 규약**(`ports/repositories/store_scope.py`)이 이 자리를 그대로 표현한다:
          · `UNSET` — 술어를 안 건다(생략이 정상인 필터의 기본값)
          · `None`  — SQL NULL(`IS NULL`). `used_at`·`revoked_at` 이 nullable 이라 성립한다
          · 경계(`store_id`)는 기본값이 없다 — 생략이 곧 fail-open 이다

        그래서 "지금 그 매장·역할 자리를 차지한 초대"는 **새 슬롯이 아니라 필터 조합**이다:

            find_all(store_id=s, invite_role=r, used_at=None, revoked_at=None)

        그 술어는 부분 UNIQUE `uq_store_invitations_open_per_store_role` 의 `WHERE` 절과
        **글자 그대로 같다.** 그래서 결과는 0 아니면 1이다 — 타입은 `list` 지만 그 사실은
        DB 제약이 지고, 부르는 쪽이 그것에 기대도 된다.

        NOTE **이 슬롯은 잠그지 않는다.** 읽은 뒤 `update` 를 거는 사이에 그 행이 소비·폐기될
        수 있다 — 그때 `update` 의 콜백은 **잠근 뒤의 값** 위에서 다시 판정한다(`update` 의
        NOTE). 부르는 쪽이 "읽은 대로 됐다"고 세면 거짓 보고가 된다.

        NOTE **만료를 거르는 축은 일부러 안 연다.** `expires_at` 필터를 두면 "쓸 수 있나"의
        일부가 SQL 로 내려간다. 만료 판정은 `StoreInvitation.is_expired(now)` 것이고
        경계(`<=`)도 거기 있다 — 필요한 쪽이 엔티티에게 묻는다. 재발급(만료된 열린 행도
        걷어야 부분 UNIQUE 슬롯이 빈다)과 폐기(만료된 것은 안 센다)의 차이는 SQL 두 문장이
        아니라 **호출부의 `is_expired` 한 줄**로 표현된다.

        NOTE **`used_at`/`revoked_at` 축은 `IS NULL` 만 말할 수 있다.** `UNSET`(안 봄)과
        `None`(비었음) 둘뿐이라 "값이 있는 것만"은 표현 못 한다. 오늘 그걸 원하는 호출자가
        없어서 안 열었다 — 생기면 그때 어휘를 정해라(`store_scope.py` 의 3어휘가 정본이다).

        NOTE **`for_update` 축은 안 연다.** 이 슬롯이 세는 것은 부분 UNIQUE
        (`uq_store_invitations_open_per_store_role`)를 여러 행 걸쳐 훑는 목록이라, 잠글
        대상이 "이 술어에 맞는 행 전부"가 된다 — 그중 실제로 고칠 행은 뒤따르는 `update`
        호출마다 하나씩이고, 그 슬롯이 자기 락 술어(`id`)로 그 한 행만 다시 잡는다(위
        NOTE). 여러 행을 미리 다 잠그는 것은 그 셋 중 나중 것들이 확정되기도 전에 앞의
        것들을 커밋까지 묶어 두는 셈이라, 오늘 이 슬롯을 부르는 세 조립(발급·폐기·소비)
        어디에도 그런 요구가 없다. 단건 R(`find_by`)만 이 인자를 받는다.
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(
        self,
        invitation_id: UUID,
        mutate: Callable[[StoreInvitation], None],
    ) -> StoreInvitation:
        """비관적 락 5단계. 무엇이 옳은지는 엔티티가 판정한다.

        1. `SELECT … WHERE id FOR UPDATE` — 0행이면 도메인 예외.
           **매장 경계 arm 은 없다** — 초대는 매장에 매달렸지만 이 슬롯이 받는 id 는
           `find_all`/`find_by` 가 이미 경계를 확정하고 준 값이다.
        2. 잠근 행 → 엔티티 복원. **저장값 그대로.**
        3. `mutate(entity)` — `revoke(now)` 또는 `use(now)`.
        4. 저장 시점 불변식 없음(한 행으로 판정된다).
        5. 통짜 UPDATE + RETURNING → 그 행으로 재구성.

        NOTE **(1)이 잠근 행은 부르는 쪽이 읽었던 행과 다를 수 있다.** `find_all`/`find_by`
        는 잠그지 않으므로 그 사이에 소비·폐기가 커밋될 수 있고, (2)는 **그 바뀐 값을**
        복원한다. 그래서 콜백이 보는 것이 최신 상태이고, 전이 가드도 거기서 돈다 —
        `revoke` 는 이미 쓰인 행에 아무것도 안 하고(`StoreInvitation.is_open`), `use` 는
        `ensure_usable` 로 거절한다. 부르는 쪽이 "읽은 대로 됐다"고 가정하면 안 된다.

        NOTE **`revoked_at`·`used_at` 은 앱 시계다** — 통짜 UPDATE 라 엔티티가 정한 값이
        그대로 간다. 성립 근거는 **폐기 쓰기 경로가 하나**라는 것이다(모듈 docstring).
        그 목록의 정본은 clock 규약 §6 의 `store_invitations` 문단과 래칫
        `_TIMESTAMP_WRITERS["store_invitations"]` 다 — 쓰기 경로를 하나 더 여는 변경은
        둘을 함께 다시 재고 갱신해야 한다.

        Raises:
            AppException: 대상이 없으면 `INVITE_INVALID`(오늘은 도달 불가 — 이 슬롯이
                받는 id 는 `find_by`/`find_all` 이 방금 준 값이다). 갈 수 없는 전이면
                콜백이 던진 것을 그대로 올린다
                (`INVITE_REVOKED`·`…_ALREADY_USED`·`…_EXPIRED`).
        """
        ...
