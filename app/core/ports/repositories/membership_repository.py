"""ports · Repository — 회원↔매장 소속(`memberships`) 한 행의 생성·되찾기·전이 계약."""

from typing import Callable, Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.member.membership import Membership


@runtime_checkable
class MembershipRepository(Protocol):
    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def create(self, membership: Membership) -> Membership:
        """세워진 소속 엔티티를 새 행으로 넣고, **저장된 행으로 다시 세워** 돌려준다.

        식별자·상태는 엔티티 팩토리(`Membership.grant`)가 정한다 — 저장소가 아니다.
        시각 두 컬럼은 반대로 **DB 가 정한다**(`server_default now()`): 엔티티가 값을 들고
        오지만 이 슬롯은 저장을 지시하지 않는다. `fetch_memberships` 의 정렬이
        `created_at` 을 쓰고 같은 컬럼을 U 가 `func.now()` 로 찍으므로, 여기만 앱 시계로
        옮기면 한 컬럼이 두 시계로 갈린다(clock 규약 §6 판정 (c)). 그래서 반환은 엔티티
        그대로가 아니라 **되읽은 행**이다.

        **저장 시점 불변식 하나**를 같은 트랜잭션에서 건다 — 회원이 active·미탈퇴이고
        매장이 연결 가능한 운영 상태인가. 한 행으로는 판정할 수 없는 규칙이라 엔티티가 못
        지고(두 엔티티에 걸친다), 조회는 어댑터가 판정은 `MembershipRulesService` 가
        진다 — U 의 저장 시점 불변식과 같은 분업이다.

        Raises:
            AppException: 회원이 active·미탈퇴가 아니면
                MemberErrorCode.MEMBER_NOT_FOUND. 매장이 없으면
                StoreErrorCode.STORE_NOT_FOUND. 매장이 연결 가능한 운영 상태
                (ACTIVE/ONBOARDING)가 아니거나 DB 제약 충돌이면
                MembershipErrorCode.MEMBERSHIP_CONFLICT.
        """
        ...

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find_by(self, *, member_id: UUID, store_id: UUID, for_update: bool = False) -> Optional[Membership]:
        """자연키 `(member_id, store_id)` 로 소속 한 건을 되찾는다. 없으면 None.

        단건 보장의 근거는 `uq_memberships_member_id_store_id`(조건 없는 UNIQUE, 두 컬럼
        NOT NULL)다 — 모듈 docstring 에 다시 재는 명령이 있다.

        **보관된 소속도 돌려준다.** 상태로 거르지 않는 것이 계약이다: 이 슬롯의 점유자는
        "없으면 만들고, 보관돼 있으면 되살린다"를 가르는 자리라, 여기서 활성만 돌려주면
        조립이 보관된 행 위에 두 번째 행을 만들려다 유니크에 부딪힌다.

        NOTE 주변 `UnitOfWork` 가 열려 있으면 **그 세션에 합류한다**. 없으면 자기 읽기
        세션을 연다.

        `for_update` — 세 축은 `StoreRepository.find` 와 같다:
          · **`True` 는 "고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧 그 행을
            고칠 자리라면 켠다. 끄고 읽으면 두 문장 사이에 남이 그 행을 바꿀 수 있다.
          · **`UnitOfWork` 안에서만 뜻이 있다.** 밖에서 켜면 읽기 세션이 그 자리에서
            끝나며 락이 풀려, 잠근 적 없는 것과 같아진다. 경계를 여는 것은 usecase 다.
          · **켜면 안 고칠 행도 커밋까지 잠근다.** 판정이 거짓으로 나 쓰기를 안 해도 락은
            남는다 — 읽고 끝낼 자리에는 켜지 마라.

        NOTE **기본값이 `False` 이고, 오늘 켜는 호출부가 하나도 없다.**
        점유자는 `MembershipGrantService` 의 `grant`·`promote_to_owner` 둘뿐이고 둘 다
        이 읽기 뒤에 `create` 또는 `update` 를 붙이는데, 어느 갈래도 이 락으로는 닫히는
        창이 없다:
          · `update` 갈래 — 그쪽이 자기 락 술어(`id` + `member_id`)로 행을 **다시 읽어**
            mutate 를 먹인다. 이 슬롯이 읽은 값을 되쓰지 않으므로 낡아도 결과가 안 갈린다.
            그리고 소속에는 D 슬롯이 없어 그 사이에 행이 사라지지도 않는다.
          · `create` 갈래 — 행이 **아직 없다**. 0행을 매치한 `SELECT … FOR UPDATE` 는
            아무것도 잠그지 않으므로(다시 재는 법은 아래) 같은 쌍의 동시 신규 삽입은
            그대로 유니크 위반으로 갈린다.
          · `grant` 는 그 위에 **읽고 끝내는 갈래**까지 있다(활성·같은 역할이면 멱등
            반환, 쓰기 0). 셋째 축이 그 자리에 켜지 말라고 말한다.
        **0행 락은 아무것도 안 잠근다**(2026-08-06 실 DB 반증). 다시 재는 법 — 두 세션으로:

            A: begin; select … where <없는 키> for update;   -- 0행
            B: begin; insert <같은 키>;                       -- 막히지 않는다(0.00s)

        대조군(행이 있는 키)은 A 가 커밋할 때까지 B 가 대기한다.

        그래서 이 인자는 오늘 **계약만 열어 둔 것**이다. 켜고 싶어지면 먼저 물을 것은
        "그 창이 이 행의 락으로 닫히나" 이고, 신규 삽입 쪽 답은 아니다(모듈 docstring 의
        부모 행 락).
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(
        self,
        *,
        member_id: UUID,
        membership_id: UUID,
        mutate: Callable[[Membership], None],
    ) -> Membership:
        """대상 행을 잠그고, 엔티티로 복원해 `mutate` 를 먹인 뒤, 통짜로 되쓴다.

        **결합 PATCH(role+status)가 한 트랜잭션으로 남는 것**이 이 슬롯을 여는 이유다 —
        둘을 갈라 두면 역할만 바뀌고 상태는 안 바뀐 중간 상태가 커밋된다. 부여·owner 이전의
        **기존 행 갈래**(재활성·승격)도 이 슬롯을 탄다.

        `member_id` 는 경계다. **락 술어에 함께 건다** — 잠그고 나서 파이썬으로 비교하면
        그 사이가 TOCTOU 창이고, 남의 소속을 오조작하는 요청이 프로세스 안까지 들어온다.
        (매장 경계가 아니라 소유 회원 경계다. `memberships` 는 회원에 매달린 행이다.)
        인자 순서는 `store_scope.py` 의 "인자 순서" 절 — 경계가 맨 앞이다.

        NOTE **엔티티에도 `member_id` 가 있는데 왜 또 받나.** 엔티티는
        이 슬롯의 `SELECT … FOR UPDATE` 의 **결과로** 세워진다 — 술어를 걸 시점에는 아직
        엔티티가 없다. 잠근 뒤에 `entity.member_id` 로 비교하는 모양은 두 가지를 못 지킨다:
        비교와 락 사이가 창이고, 무엇보다 **이미 남의 행을 잠근 뒤**다.
        그리고 이 값은 엔티티에서 파생된 것이 아니라 **클라이언트가 따로 주는 값**이다 —
        라우트가 `/dashboard/users/{member_id}/memberships/{membership_id}` 라 둘이 각각
        오고, 경계를 안 걸면 `PATCH /users/{A}/memberships/{B의 소속 id}` 가 통한다.
        `MembershipGrantService` 처럼 바로 위에서 `find_by(member_id=…)` 로 찾은 행을 넘기는
        호출부에서는 값이 겹치지만, 그 조회는 잠그지 않으므로 여기서 다시 거는 것이 재확인이다.

        **저장 시점 불변식 둘**을 mutate 전/후 스냅샷 비교로 같은 트랜잭션에서 건다:
          ① 활성 owner 에서 벗어나면(강등 또는 보관) — 그 매장에 활성 owner 가 남는지 센다.
          ② 비활성 → 활성으로 되살리면 — 회원·매장이 지금도 연결 가능한지 본다.

        NOTE **mutate 가 아무것도 안 바꿔도 UPDATE 는 발행된다**(따라서 `updated_at` 이
        오른다). 이미 owner·active 인 대상에 owner 이전을 다시 걸어도 조건 없이 UPDATE 가
        나가는 것이 계약이다.

        Raises:
            AppException: 대상 소속을(`membership_id` + `member_id` 로 특정) 못 찾으면
                MembershipErrorCode.MEMBERSHIP_NOT_FOUND. 이 변경이 매장에 활성
                owner 를 하나도 안 남기면 MembershipErrorCode.LAST_OWNER_FORBIDDEN.
                재활성 시 회원이 active·미탈퇴가 아니면
                MemberErrorCode.MEMBER_NOT_FOUND, 매장이 없으면
                StoreErrorCode.STORE_NOT_FOUND, 매장이 비운영이거나 DB 제약 충돌이면
                MembershipErrorCode.MEMBERSHIP_CONFLICT.
        Returns:
            갱신된 행으로 재구성한 소속. `| None` 은 없다.
        """
        ...
