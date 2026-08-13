r"""ports · Repository — 리프레시 토큰(`refresh_tokens`) 한 행의 발급·되찾기·폐기 계약(정본).

무엇을 할 수 있는가만 있고 어떻게는 없다. 몸통이 빈 것은 누락이 아니라 구현을 어댑터에
위임한 것이다 — 구현체는 `PostgresRefreshTokenRepository`(outbound 어댑터). 우리 저장소를
향하는 저장소 포트라 오가는 것은 엔티티 `RefreshToken` 이다: 만료·폐기·소유자 대조 판정이
그 엔티티에 있고, 포트가 읽기 모델을 주고받으면 그 판정이 호출자마다 원시 비교로 복제된다.

## 저장 불변식 — 활성 토큰은 회원당 최대 1행

실측(2026-08-02 라이브 Postgres). 다시 재는 명령은 `\d refresh_tokens` 다:

    PRIMARY KEY pk_refresh_tokens              (id)
    UNIQUE      uq_refresh_tokens_active_member (member_id) WHERE revoked_at IS NULL

같은 회원에 활성 행을 하나 더 넣으면 그 인덱스가 거절한다(실측:
`duplicate key value violates unique constraint "uq_refresh_tokens_active_member"`).
**부분** 유니크라 술어 밖(폐기된 토큰)에서는 회원당 여러 행이다 — 같은 실측에서 한 회원의
행을 세니 3이었고 그중 활성이 1이었다.

그래서 **`find_by` 를 열지 않는다.** `(member_id)` 는 단건 주장(`| None`)을 지지받지
못한다(`tests/unit/test_orm_conventions.py` 의 `_CONDITIONAL_UNIQUE_INDEXES` 가 이 인덱스를
`find_by` 후보에서 빼는 것을 검사한다). "그 회원의 활성 토큰"은 새 슬롯이 아니라 `find_all`
의 필터 조합이다 — `revoked_at=None` 이 그 부분 유니크의 `WHERE` 절과 글자 그대로 같다.

## 슬롯

    발급  `replace_active(member_id, token, now=…)`  그 회원의 활성 토큰을 갈아 끼운다
    회전  `rotate_active(old_id, token, now=…)`      제출된 그 토큰을 갈아 끼운다
    C     `create(token)`                            한 행 INSERT
    R     `find(id, for_update=…)` · `find_all(member_id=…, revoked_at=…)`
    U     `update(id, mutate)`                       잠그고 → 복원 → 콜백 → 통짜 되쓰기

- **발급·회전을 한 슬롯으로 접지 않는다.** 전이가 반대다 — 이미 폐기된 행을 만났을 때
  발급은 조용히 넘어가고 회전은 거절한다(각 슬롯 docstring). 한 시그니처로 접으면 어느
  한쪽이 반드시 틀린다.
- **D 가 없다.** 폐기는 삭제가 아니라 `revoked_at` 상태 전이다. `refresh_tokens` 에서 행을
  지우는 코드가 오늘 없다(세는 명령은 `update` docstring).
- **매장 경계 인자가 없다.** `refresh_tokens` 는 매장에 안 매달린다(설계문서 규칙 4).
  "계약 통일"을 이유로 죽은 `store_id` 를 두면 *이 엔티티에 매장 경계가 있다*는 거짓 신호가
  된다. `find_all` 의 경계는 `member_id` 이고, 그 비대칭은 래칫이 안다
  (`tests/unit/test_orm_conventions.py` 의 `_STORE_UNBOUND_FIND_ALL`).
- **트랜잭션은 위층, 락은 여기.** 어디부터 어디까지 함께 되돌릴지는 `UnitOfWork`
  (`ports/unit_of_work.py`)가 정하고, 어느 행을 잠글지는 슬롯이 정한다. 발급·회전 두 슬롯은
  주변 트랜잭션이 있으면 합류하므로 위층이 그것을 위해 경계를 따로 열 필요가 없다.
- **미해결** — `ensure_dev_membership_context` 는 이 포트에서 유일하게 `refresh_tokens` 를
  한 줄도 안 건드린다(그 슬롯 docstring).
"""

from datetime import datetime
from collections.abc import Callable
from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.ports.contracts.session import SessionContextView
from app.core.ports.repositories.store_scope import UNSET, Unset


@runtime_checkable
class RefreshTokenRepository(Protocol):
    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def replace_active(self, member_id: UUID, token: RefreshToken, *, now: datetime) -> RefreshToken:
        """그 회원의 활성 토큰을 이 토큰으로 **갈아 끼운다** — 폐기와 삽입이 한 덩어리다.

        **왜 원자인가.** `uq_refresh_tokens_active_member (member_id) WHERE revoked_at IS NULL`
        가 "회원당 활성 토큰 1개"를 지킨다. 선행 폐기와 새 행 INSERT 가 갈리면 "폐기만 되고
        새 토큰은 없는" 반쪽이 남는다 — 그건 **저장 불변식**이라 경계도 저장소가 진다.

        **무엇을 발급할지는 도메인이 정한다.** 이 슬롯은 이미 세워진 엔티티를 **받아서
        쓰기만** 한다 — 클레임·TTL·식별자를 여기서 만들지 않는다. 폐기는 SQL 술어가 아니라
        엔티티 전이 `RefreshToken.revoke` 를 탄다(멱등: 이미 폐기된 행은 조용히 넘어간다).

        걷을 활성 행은 **최대 1개**이고 이 시그니처가 그것을 말한다 — 일괄 폐기가 아니다.

        **주변 트랜잭션이 있으면 합류한다**(`write_tx` 의 ambient 세션). 그래서 초대 소비처럼
        더 큰 덩어리 안에서 불러도 중첩이 안 생긴다 — 거절되는 것은 `UnitOfWork` 를 두 번
        여는 것뿐이고 이 슬롯은 그것을 열지 않는다.

        Args:
            member_id: 활성 토큰을 갈아 끼울 회원.
            token: 새로 남길 토큰. 식별자·만료까지 이미 정해져 있다.
            now: 선행 토큰의 폐기 시각.
        Returns:
            방금 남긴 토큰(저장된 행으로 재구성).
        """
        ...

    def rotate_active(self, old_token_id: UUID, token: RefreshToken, *, now: datetime) -> RefreshToken:
        """제출된 그 토큰을 이 토큰으로 **회전한다** — 폐기와 삽입이 한 덩어리다.

        `replace_active` 와 원자성 이유는 같고(같은 부분 유니크), **두 가지가 다르다.**

        ① **무엇을 폐기하나.** 저쪽은 회원 기준으로 활성 행을 걷고, 여기는 호출자가 손에 쥔
           바로 그 토큰을 지목한다. 회전은 "제출된 것"이 폐기 대상이어야 한다.
        ② **이미 폐기된 걸 만났을 때.** 저쪽은 `RefreshToken.revoke` 라 조용히 넘어가고,
           여기는 `revoke_for_rotation` 이라 **거절한다**. 회전 경로에서 그 상황은 탈취
           정황이고, 흡수하면 거절이 유니크 위반의 무번역 500 으로 바뀐다.

        같은 "이미 폐기됨"이 한쪽에서는 정상(로그아웃 중복)이고 한쪽에서는 사고라, 두 슬롯을
        한 시그니처로 접으면 어느 한쪽이 반드시 틀린다.

        **판정과 폐기 사이에 창이 없다.** U 슬롯의 `SELECT … FOR UPDATE` 가 경쟁하는 회전을
        직렬화하고, 뒤에 온 쪽은 락을 얻은 뒤 갱신된 행으로 복원되므로 폐기된 상태를 본다
        (조회-후-검사가 아니다). 그 등가성은 믿음이 아니라 측정 대상이다 —
        `tests/integration/test_postgres_refresh_token_repository_db.py` 의
        `test_concurrent_rotate_of_the_same_token_lets_exactly_one_win` 이 스레드 둘로 잰다.

        Args:
            old_token_id: 폐기할 토큰. 호출자가 검증한 클레임의 식별자다.
            token: 새로 남길 토큰. 식별자·만료까지 이미 정해져 있다.
            now: 폐기·발급 기준 시각.
        Returns:
            방금 남긴 토큰(저장된 행으로 재구성).
        Raises:
            AppException: 지목한 토큰이 이미 폐기됐으면 `AUTH_REFRESH_TOKEN_REVOKED`
                (엔티티 전이가 던진다). 행이 없으면 U 슬롯이 부재를 예외로 만든다.
        """
        ...

    def create(self, token: RefreshToken) -> RefreshToken:
        """리프레시 토큰 한 행을 만든다 — INSERT 한 문장이다.

        **선행 행 폐기가 여기 없다.** 그 판정은 엔티티 전이(`RefreshToken.revoke` /
        `.revoke_for_rotation`)가 U 슬롯을 타고, 두 문장을 한 트랜잭션에 두는 것은
        `UnitOfWork` 가 진다.

        **`id` 를 엔티티가 들고 온다 — 이 레포에서 예외인 자리다.** 다른 엔티티의 팩토리는
        식별자를 안에서 uuid7 로 만드는데 `RefreshToken.issue` 만 `id` 를 인자로 받고 그
        값이 uuid4 다. 이유는 그 값이 **JWT 페이로드의 `jti` 로 나가** 발급된 토큰과 같아야
        하기 때문이다 — 안에서 만들면 토큰에 실린 값과 저장된 값이 갈리고
        `RefreshToken.matches` 대조가 항상 실패한다(엔티티 docstring).

        NOTE **시각 두 컬럼은 엔티티 값을 그대로 쓴다**(앱 시계). `created_at` 에
        `server_default now()` 가 붙어 있지만 여기서 발급 시각을 명시하므로 그 기본값에
        닿지 않는다 — clock 규약 §4 판정 (a)(b)(c) 를 전부 통과한 자리다. 쓰기 목록의
        정본은 `tests/unit/test_clock_injection_convention.py` 의
        `_TIMESTAMP_WRITERS["refresh_tokens"]` 다.

        Returns:
            INSERT 의 `RETURNING` 행으로 **재구성한** 토큰(정본 C 규칙). 오늘 그 반환을
            읽는 호출자는 없다 — 세션 토큰쌍은 `TokenIssuer` 가 만들고, 저장은 나중에
            회전·폐기를 판정할 근거를 남기는 것뿐이다. 그래도 `-> None` 이 아닌 이유는
            C 슬롯의 반환형이 전 도메인 공통 계약이기 때문이다(설계문서 "반환형" 표).
        Raises:
            AppException: 같은 회원에게 활성 토큰이 이미 있어
                `uq_refresh_tokens_active_member` 가 걸리면. 부르는 쪽이 같은 트랜잭션에서
                `find_all`(활성 필터) → `update`(폐기) 를 먼저 하면 도달하지 않는다 —
                이 예외는 그 순서를 빠뜨렸다는 신호다.
        """
        ...

    # ------------------------------------------------------------------ #
    # 미해결 — 정본 슬롯이 아니다                                            #
    # ------------------------------------------------------------------ #

    def ensure_dev_membership_context(self) -> SessionContextView:
        """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment.

        TODO **자리가 미정인 슬롯이다.** 이 포트에서 유일하게 `refresh_tokens` 를 한 줄도
        안 건드리고, `members`·`stores`·`memberships` 를 upsert 한다 — 포트 이름과 어긋난다.

        **옮기지 않고 둔다**(은수 결정). 목적지가 없어서가 아니다 — Member·Membership 포트는
        이미 정본 슬롯으로 접혔다. 어느 목적지가 옳은지 판단이 안 서고, 이것 하나를 위해
        포트를 새로 파는 것도 과하다.

        **여기 있는 대가**: 이 포트가 `SessionContextView` 를 알아야 하고, 어댑터 생성자가
        `dev_seed_fn` 을 받는다. 정산 계획은 이전이 아니라 **제거**다 — 배포 전에
        `DevAuthTokenUsecase` 와 함께 나가면 그 배관도 같이 사라진다.

        Raises:
            RuntimeError: `dev_seed_fn`이 주입되지 않은 채(container를 거치지 않고)
                호출되면.
        """
        ...

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, token_id: UUID, *, for_update: bool = False) -> Optional[RefreshToken]:
        """토큰 하나를 찾는다. 매장 경계 인자는 없다(매장에 안 매달린 엔티티).

        NOTE **폐기된 토큰도 그대로 반환한다.** `None` 은 "행 자체가 없다"만 뜻하고
        폐기 여부와 무관하다. 이 계약에 **재사용 탐지가 매달려 있다** —
        `RefreshTokenUsecase` 는 폐기된 행을 읽어야 `auth_token_reuse` security 로그를
        남기고 `AUTH_REFRESH_TOKEN_REVOKED` 를 준다. 여기 `revoked_at IS NULL` 술어를
        더하면 그 경로가 **조용히 `AUTH_TOKEN_INVALID`(위조)로 바뀌고 탐지 로그가
        사라진다.**

        복원은 **저장값 그대로**다. 표시 판정이나 관용 강하가 섞이면 U 의 통짜 UPDATE
        가 그 값을 DB 에 굳힌다.

        `for_update` — 세 축은 `StoreRepository.find` · `MembershipRepository.find_by` 와
        같다:
          · **`True` 는 "고칠 셈으로 읽는다"는 뜻이다.** 읽은 값으로 판정해 곧 그 행을
            고칠 자리라면 켠다. 끄고 읽으면 두 문장 사이에 남이 그 행을 바꿀 수 있다.
          · **경계 안에서만 뜻이 있다.** 락은 트랜잭션이 끝나면 풀리므로, 읽기 세션이 그
            자리에서 끝나면 잠근 적 없는 것과 같아진다. 경계를 여는 것은 usecase 다.
          · **켜면 안 고칠 행도 커밋까지 잠근다.** 판정이 거짓으로 나 쓰기를 안 해도 락은
            남는다 — 읽고 끝낼 자리에는 켜지 마라.

        NOTE **기본값이 `False` 이고, 오늘 켜는 호출부가 하나도 없다.** 점유자는
        `RefreshTokenUsecase`(회전 앞 조회)와 `LogoutUsecase`(폐기 앞 조회) 둘이고, 둘 다
        이 읽기 뒤에 U 를 타는데 **U 가 자기 락 술어로 그 행을 다시 읽어** mutate 를
        먹인다 — 이 슬롯이 읽은 값을 되쓰지 않으므로 낡아도 결과가 안 갈린다. 그래서 이
        인자는 계약만 열어 둔 것이고, **이걸로 닫히는 창이 있다고 쓰지 않는다.**
        NOTE 켜기 전에 확인할 것이 하나 더 있다 — 이 슬롯의 구현은 주변 트랜잭션에
        **합류하지 않는다**(어댑터 docstring). 합류하지 않는 읽기에서 켜면 락이 그 호출을
        넘기지 못한다.
        """
        ...

    def find_all(
        self,
        *,
        member_id: UUID,
        revoked_at: None | Unset = UNSET,
    ) -> list[RefreshToken]:
        """그 회원의 토큰을 준다. 선택 필터로 좁힌다.

        **3어휘 규약**(`ports/repositories/store_scope.py`)이 이 자리를 그대로 표현한다:
          · `UNSET` — 술어를 안 건다(생략이 정상인 필터의 기본값)
          · `None`  — SQL NULL(`IS NULL`). `revoked_at` 이 nullable 이라 성립한다
          · 경계(`member_id`)는 기본값이 없다 — 생략이 곧 fail-open 이다

        NOTE **경계가 `store_id` 가 아니라 `member_id` 다.** `refresh_tokens` 에 매장 컬럼이
        없다(설계문서 규칙 4). 래칫이 그 비대칭을 안다 — `test_orm_conventions.py`
        의 `_STORE_UNBOUND_FIND_ALL` 에 이 파일이 등록돼 있고, 그 등록이 "경계 인자가 뭔지"를
        말한다. 등록 없이 `store_id` 를 빼면 그 래칫이 fail-open 으로 잡는다.

        그래서 "지금 그 회원의 세션을 쥔 토큰"은 **새 슬롯이 아니라 필터 조합**이다:

            find_all(member_id=m, revoked_at=None)

        그 술어는 부분 유니크 `uq_refresh_tokens_active_member` 의 `WHERE` 절과 **글자
        그대로 같다.** 그래서 결과는 0 아니면 1이다 — 타입은 `list` 지만 그 사실은 DB 제약이
        지고, 부르는 쪽이 그것에 기대도 된다(모듈 docstring 의 실측).

        NOTE **만료를 거르는 축은 일부러 안 연다.** `expires_at` 필터를 두면 "쓸 수 있나"의
        일부가 SQL 로 내려간다. 만료 판정은 `RefreshToken.is_expired(now)` 것이고 경계(`<=`)도
        거기 있다 — 필요한 쪽이 엔티티에게 묻는다. 발급 경로가 선행 토큰을 걷을 때 만료
        여부를 안 보는 것도 그래서다: 만료된 활성 행도 부분 유니크 슬롯을 차지하므로 걷어야
        한다.

        NOTE **`revoked_at` 축은 `IS NULL` 만 말할 수 있다.** `UNSET`(안 봄)과 `None`(비었음)
        둘뿐이라 "폐기된 것만"은 표현 못 한다. 오늘 그걸 원하는 호출자가 없어서 안 열었다 —
        생기면 그때 어휘를 정해라(`store_scope.py` 의 3어휘가 정본이다).

        NOTE **`for_update` 축도 없다.** 이 조합이 0행일 때(활성 토큰이 없는 회원) 잠글
        대상이 아예 없고, **0행 락은 아무것도 안 잠근다**(2026-08-06 실 DB 반증: A 가 없는
        키를 `FOR UPDATE` 로 잡아도 B 의 같은 키 INSERT 가 0.00s 로 통과했다. 대조군은 5초
        대기). 1행일 때는 뒤따르는 U 가 자기 락 술어로 그 행을 다시 잡는다.

        복원은 `find` 와 같이 **저장값 그대로**다.
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(self, token_id: UUID, mutate: Callable[[RefreshToken], None]) -> RefreshToken:
        """대상을 잠그고 → 엔티티로 복원해 → `mutate` 를 먹이고 → 통짜로 되쓴다.

        5단계:
          1. `SELECT … WHERE id = :id FOR UPDATE` — 0행이면 즉시 예외.
             **매장 경계 arm 이 없다** — 이 테이블에 그런 컬럼이 없다.
          2. 잠근 행 → 엔티티 복원(저장값 그대로).
          3. `mutate(entity)`.
          4. 통짜 UPDATE + `RETURNING *`.
          5. 그 행으로 재구성해 반환.

        폐기 전이는 이 슬롯을 탄다 — 로그아웃과 발급 경로의 선행 토큰 걷기가
        `RefreshToken.revoke`(조용히 멱등)를, 회전이 `RefreshToken.revoke_for_rotation`
        (이미 폐기됐으면 거절)을 콜백으로 먹인다. 호출부를 세는 명령(다른 도메인 서비스의
        같은 철자도 함께 잡힌다 — 파일 이름으로 갈라 읽어라):
        `grep -rn "repository.update(" app/core/application/auth app/core/domain/services`

        NOTE **회전의 CAS 가 이 락에 얹혀 있다.** "판정과 폐기 사이에 창이 없다"는 보장을
        (1)의 `FOR UPDATE` + (2)의 **잠근 뒤 복원**이 진다. READ COMMITTED 에서
        `SELECT … FOR UPDATE` 는 락을 얻은 뒤 최신 커밋본을 다시 읽으므로, 경쟁하는 회전 둘
        중 나중 것은 폐기된 엔티티를 복원하고 (3)에서 거절된다. 믿은 것이 아니라 실 DB
        동시성 테스트로 쟀다
        (`tests/integration/test_postgres_refresh_token_repository_db.py`).

        NOTE **폐기 멱등의 보장은 두 겹이고, "좁혔다"까지만 주장한다.** 최초 폐기 시각이
        보존돼야 한다(감사 로그가 그 시각을 근거로 삼는다):
          · **동시 폐기 경쟁은 (1)의 행 락이 닫는다.** 두 요청이 직렬화되고, 뒤에 온
            쪽은 (2)에서 `revoked_at` 이 이미 채워진 엔티티를 복원하므로
            `RefreshToken.revoke()` 의 `if self.revoked_at is None` 이 no-op 이 된다.
          · **남은 창은 콜백이다.** `mutate` 가 `entity.revoked_at = …` 로 직접 대입하면
            (4)의 통짜 UPDATE 가 그대로 덮어쓴다. `refresh_tokens` 에 그것을 막을
            **CHECK 도 트리거도 없다**(`migrations/…mvp_schema.py` 의 이 테이블에는 PK ·
            FK · 부분 유니크 인덱스뿐이다 — 확인하고 감수한 사실이지 "있다"고 믿은 것이
            아니다). 즉 보장은 `RefreshToken.revoke()` 한 줄과 "콜백은 엔티티 메서드만
            부른다"는 규약에 달려 있다.

        **`mutate` 계약 — 엔티티 메서드만 부른다.** 콜백이 도는 동안 (1)의 행 락이
        유지된다. 콜백 안에서 저장소를 조회하거나 외부 I/O 를 하면 그 왕복만큼 락이
        잡히고, 콜백이 자기 락을 더 잡으면 호출자별로 락 순서가 갈려 데드락이 난다.

        반환형은 `-> RefreshToken` 고정이다(`Optional` 금지) — 부재는 예외로 말한다.
        NOTE **오늘 그 반환을 읽는 호출자는 0이다.** `LogoutUsecase` 는 `{"logged_out": True}`
        만 돌려주고 갱신된 행을 안 본다. 그래도 `-> None` 으로 두지 않는 이유는 U 슬롯의
        반환형이 전 도메인 공통 계약이기 때문이다(설계문서 "반환형" 표).

        NOTE **부재가 곧 실패다 — 0행 무음이 아니다.** 이 슬롯은 대상을 잠그므로 행이 없으면
        예외를 던진다. 로그아웃은 바로 앞에서 `find` 로 존재를 확인하고 이미 폐기된 토큰이면
        아예 부르지 않고, 회전도 같은 `find` 를 먼저 태운다. 그래서 부재가 도달하는 것은 그
        사이에 행이 사라지는 창뿐이다 —
        **`refresh_tokens` 에서 행을 지우는 코드는 오늘 없다.** 세는 명령:
        `grep -rnE "RefreshTokenRow|refresh_tokens" app scripts migrations --include=*.py --include=*.sh`
        — 그 출력에 DELETE 가 있는지 본다. **부재를 직접
        grep 하지 않는다**: `delete(RefreshTokenRow` 로 좁히면 빈 출력이 돌아오는데, 그것이
        "지우는 코드가 없다" 인지 "행 클래스 이름이 바뀌어 명령이 썩었다" 인지 구별해 주지
        않는다(같은 병으로 실제 사고가 났다 — `telemetry_repository.create` docstring).
        그래서 이 예외는 도달 불가로 보되, 도달했을 때의 코드는 `find` 가 `None` 일 때와
        같은 `AUTH_TOKEN_INVALID` 로 맞춰 로그아웃의 wire 계약(401)을 보존한다.

        NOTE **부재 코드는 회전 경로에서도 `AUTH_TOKEN_INVALID` 다.** `RefreshTokenUsecase`
        가 바로 앞에서 `find` 로 부재를 걸러 같은 코드를 주므로 두 경로가 한 코드로 모인다 —
        밖으로 나가는 wire 계약은 폐기(`AUTH_REFRESH_TOKEN_REVOKED`)와 부재를 구별한다.

        Raises:
            AppException(AuthErrorCode.AUTH_TOKEN_INVALID): 대상 행이 없을 때.
            AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED): 콜백이
                `revoke_for_rotation` 이고 잠근 행이 이미 폐기돼 있을 때(콜백이 던진다).
            그 밖: `mutate` 가 던진 도메인 예외는 그대로 올라가고 UPDATE 는 발행되지 않는다.
        """
        ...
