from collections.abc import Callable
from typing import Optional, cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    insert,
    select,
    update,
)
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, AuthErrorCode
from app.core.adapters.outbound.persistence.orm.auth import (
    RefreshTokenRow,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.ports.repositories.auth_repository import (
    AuthMembershipContext,
)


class PostgresAuthRepository:
    """인증 저장소 어댑터 — refresh token 수명주기를 Postgres에 SQLAlchemy 표현식으로
    구현한다(포트 `AuthRepository` 구현).

    활성 멤버십 컨텍스트 조회(`find_active_membership_context_by_member_id`
    ·`..._and_store_id`)는 조회 포트 `AuthQueries` 구현
    (`postgres_auth_queries.PostgresAuthQueries`)으로 갈라져 나갔다 — 독립성 계약이
    파일 단위라 두 파일은 서로를 import 하지 않는다. 그때 함께 쓰던 조인 SELECT
    (`_membership_context_select`)와 행→값객체 매퍼(`_context`)는 접두사 없는 공유 모듈
    `auth_membership_context`로 올라갔다.

    슬롯:
    - 원자 `issue` / `rotate` — 발급·회전. 둘 다 "선행 행 폐기 UPDATE + 새 행 INSERT"
      가 한 트랜잭션이다(포트 docstring 의 근거).
    - R `find` · U `update` — 조회·폐기. 폐기는 `revoke_refresh_token` 이 U 로 내려온
      것이다.
    - `ensure_dev_membership_context` — dev 전용 시드 경로. 실제 구현(`dev_seed`
      모듈의 함수)은 이 저장소가 import하지 않는다 — container가 생성자로
      주입한 `dev_seed_fn` 콜러블을 호출만 한다. 이 저장소는 `dev_seed`가 무엇인지
      몰라도 되고(어댑터가 다른 어댑터를 아는 게 아니라 포트 뒤에서 협력하는 것), `dev_seed`
      쪽은 `auth_membership_context`의 `_membership_context_select`/`_context`를 그대로
      재사용한다(dev 전용 코드가 프로덕션 코드를 아는 방향 — 반대는 아니다).

    메서드 하나 = `Session` 하나(open→flush→commit/rollback→close) — 메서드=트랜잭션
    경계를 유지한다. 생성자로 주입받은 `sessionmaker`를 사용한다. 쓰기 메서드는
    `write_tx()`로 열고 읽기 메서드는 `session_factory()`를 직접 연다 — 어느 헬퍼를
    쓰는지가 곧 그 메서드의 읽기/쓰기 구분이다.

    ⚠️ **`refresh_tokens` 의 시각 두 컬럼은 앱 시계다**(clock 규약 §4 판정 (a)(b)(c)
    전부 통과). `created_at` 은 엔티티가 들고 온 발급 시각을 그대로 넣고, `revoked_at`
    은 세 쓰기 경로가 전부 앱 시계 값을 쓴다(`issue`/`rotate` 의 선행 폐기 =
    새 토큰의 `created_at`, U = `mutate` 가 엔티티에 박은 값). 하나라도 `func.now()`
    로 되돌리면 한 컬럼이 두 시계로 갈린다((c) 위반). 쓰기 경로 목록의 정본은
    `tests/unit/test_clock_injection_convention.py` 의 `_TIMESTAMP_WRITERS` 다.
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        dev_seed_fn: Callable[[sessionmaker[Session]], AuthMembershipContext] | None = None,
    ):
        self.session_factory = session_factory
        # dev 전용 시드 구현(`dev_seed.ensure_dev_membership_context`)은 container가
        # 주입한다 — 이 저장소가 `dev_seed` 모듈을 top-level/지연 어느 쪽으로도 import하지
        # 않게 하기 위함(어댑터가 다른 어댑터를 직접 부르지 않는다는 규율).
        self._dev_seed_fn = dev_seed_fn

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _refresh_token(row: RowMapping) -> RefreshToken:
        """정본 복원 — 저장값 그대로. U 슬롯이 쓰는 자리다.

        컬럼과 엔티티 필드가 1:1 이라 그대로 펼친다. 그 1:1 이 깨지는 순간은
        `tests/unit/test_orm_conventions.py` 의
        `test_stored_columns_and_entity_fields_are_one_to_one` 이 잡는다 —
        pydantic 기본이 `extra='ignore'` 라 컬럼이 하나 늘면 **예외 없이** 버려진다.
        """
        return RefreshToken(**row)

    @staticmethod
    def _insert_refresh_token(session: Session, token: RefreshToken) -> None:
        """새 토큰 행 INSERT — `issue` 와 `rotate` 가 공유하는 **한 문장**.

        두 원자가 각자 INSERT 를 적으면 계약이 두 벌이 되고, 무엇보다 컬럼 드리프트
        래칫이 그것을 못 잰다: `_sole_values_call_keys` 는 "슬롯 하나 = `.values()`
        하나"를 전제하는데 `issue`/`rotate` 는 각각 폐기 UPDATE 의 `.values()` 를 이미
        하나씩 갖고 있다. INSERT 를 여기 한 자리로 모아야 그 등록부
        (`_ATOMIC_CREATE_SLOTS`)에 올릴 수 있다. **"위반 0"과 "검사기가 안 봄"은 다르다.**

        `.values()` 는 `refresh_tokens` 의 다섯 컬럼을 **전부** 적는다 — DB 가 정하는
        컬럼이 없다는 뜻이다. `created_at` 은 `server_default now()` 가 붙어 있지만
        여기서 앱 시계 값을 명시하므로 그 기본값에 닿지 않는다(clock 규약 §4: 이 컬럼은
        (a) `now()` 와 직접 비교되지 않고 (b) 정렬·커서에 안 얹히며 (c) 다른 쓰기 경로도
        전부 앱 시계다 — 읽는 소비자를 찾지 못했다. 세는 명령:
        `grep -rn "refresh_tokens" --include=*.py app | grep -i created_at`).
        ⚠️ `server_default` 자체는 지우지 마라 — 그 컬럼은 NOT NULL 이고, 이 문장 밖에서
        행을 넣는 경로(psql·수동 시드)가 생기면 그때 필요하다.
        """
        tokens = RefreshTokenRow.__table__
        session.execute(
            insert(tokens).values(
                id=token.id,
                member_id=token.member_id,
                expires_at=token.expires_at,
                revoked_at=token.revoked_at,
                created_at=token.created_at,
            )
        )

    def ensure_dev_membership_context(self) -> AuthMembershipContext:
        """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment.

        dev 전용 seed 구현은 `dev_seed` 모듈에 있다(위치만 이동, 동작 동일). 저장소는
        포트 계약(시그니처)만 유지한 채 생성자로 주입받은 `dev_seed_fn`을 호출만 한다 —
        `dev_seed` 모듈 자체를 import하지 않는다(어댑터가 다른 어댑터를 직접 부르지
        않는다는 규율. 배선은 container가 한다).

        ⚠️ 이 메서드는 `refresh_tokens` 를 한 줄도 안 건드린다 — 소속 포트가 미정이라
        여기 남아 있는 것이다(포트 docstring 의 미해결 ④).

        Raises:
            RuntimeError: `dev_seed_fn`이 주입되지 않은 채(container를 거치지 않고)
                호출되면.
        """
        if self._dev_seed_fn is None:
            raise RuntimeError(
                "ensure_dev_membership_context requires dev_seed_fn to be injected (see container.py)"
            )
        return self._dev_seed_fn(self.session_factory)

    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def issue(self, token: RefreshToken) -> None:
        with write_tx(self.session_factory) as session:
            # D-auth 판정(잔류·원자성): "회원당 활성 refresh token은 1개" 불변식을
            # 지키려면 기존 활성 토큰 폐기와 새 토큰 INSERT가 한 트랜잭션 안에서
            # 함께 일어나야 한다. 이 결정을 도메인으로 올려 "폐기 호출 → 생성 호출"
            # 두 번의 저장소 왕복으로 쪼개면, 그 사이 창(window)에 동시 로그인 요청이
            # 끼어들어 활성 토큰이 2개가 될 수 있다(TOCTOU). 세션 하나 = 트랜잭션
            # 하나인 이 메서드 경계 안에서만 원자적으로 보장된다.
            #
            # 폐기 시각은 **새 토큰의 발급 시각**이다(앱 시계). 전에는 `func.now()`
            # 였는데, U 슬롯이 `revoked_at` 에 엔티티 값(= usecase 의 `self.clock()`)을
            # 쓰게 되면서 한 컬럼이 두 시계로 갈리게 됐다 — clock 규약 §4 판정 (c) 가
            # 막는 그 상태다. 그래서 세 쓰기 경로를 앱 시계로 모았다.
            tokens = RefreshTokenRow.__table__
            session.execute(
                update(tokens)
                .where(
                    tokens.c.member_id == token.member_id,
                    tokens.c.revoked_at.is_(None),
                )
                .values(revoked_at=token.created_at)
            )
            self._insert_refresh_token(session, token)

    def rotate(self, old_id: UUID, new_token: RefreshToken) -> None:
        tokens = RefreshTokenRow.__table__
        with write_tx(self.session_factory) as session:
            result = cast(
                CursorResult,
                session.execute(
                    update(tokens)
                    .where(
                        tokens.c.id == old_id,
                        tokens.c.revoked_at.is_(None),
                    )
                    .values(revoked_at=new_token.created_at)
                ),
            )
            if result.rowcount != 1:
                # D-device(D29) 대상 검토: AuthErrorCode는 채널 이름이 아니라 auth 바운디드
                # 컨텍스트 소유 코드다(domain.services.auth_service·application.auth.*가 이미
                # 같은 카탈로그를 도메인/애플리케이션 레이어에서 직접 쓴다) — DashboardErrorCode·
                # MobileErrorCode 같은 채널 어휘가 아니므로 이 자리는 대상에서 제외한다.
                #
                # D-auth 판정(잔류·원자성): `WHERE id = old_id AND revoked_at IS NULL`
                # 조건부 UPDATE + rowcount 검사는 토큰 재사용(탈취된 토큰의 재-rotate 시도)을
                # 잡는 원자적 CAS(compare-and-swap)다. "먼저 조회해서 폐기 여부를 판정한 뒤
                # UPDATE"로 도메인에 옮기면 조회와 갱신 사이에 경쟁 조건이 생겨, 정확히 이
                # 코드가 막으려는 재사용 공격 창이 다시 열린다.
                #
                # 여기서 예외를 내면 아래 INSERT 는 발행되지 않고 `write_tx` 가 커밋 없이
                # 끝나 롤백된다 — 실패한 회전의 새 행이 남으면 안 된다.
                raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
            self._insert_refresh_token(session, new_token)

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, token_id: UUID) -> Optional[RefreshToken]:
        # ⚠️ `revoked_at IS NULL` 술어를 여기 더하지 마라 — 폐기된 토큰을 그대로
        #    돌려주는 것이 계약이고, 재사용 탐지(`RefreshTokenUsecase` 의
        #    `auth_token_reuse` security 로그)가 그것에 매달려 있다(포트 docstring).
        tokens = RefreshTokenRow.__table__
        with self.session_factory() as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)
            # 으로 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다. `.first()` 는 2행이
            # 나와도 첫 번째를 조용히 돌려주므로 주장이 깨져도 아무도 모른다.
            row = session.execute(select(tokens).where(tokens.c.id == token_id)).mappings().one_or_none()
        if row is None:
            return None
        return self._refresh_token(row)

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(self, token_id: UUID, mutate: Callable[[RefreshToken], None]) -> RefreshToken:
        tokens = RefreshTokenRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 대상 행을 잠근다. 매장 경계 arm 은 없다 — 이 테이블에 그 컬럼이 없고,
            #     refresh token 은 매장에 안 매달린다(설계문서 규칙 4).
            locked = (
                session.execute(select(tokens).where(tokens.c.id == token_id).with_for_update())
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)

            # (2) 잠근 행 → 엔티티 복원. **저장값 그대로.**
            #     이 락이 구 `coalesce(revoked_at, now())` 가 지던 경쟁을 대신 닫는다:
            #     동시 폐기 두 요청이 직렬화되고, 뒤에 온 쪽은 여기서 `revoked_at` 이
            #     이미 채워진 엔티티를 복원하므로 `RefreshToken.revoke()` 의
            #     `if self.revoked_at is None` 이 no-op 이 된다 → 최초 시각이 보존된다.
            #     ⚠️ 남은 창은 콜백이다(포트 docstring "좁혔다" 절). DB 에 CHECK 도
            #     트리거도 없다 — 확인하고 감수한 사실이다.
            entity = self._refresh_token(locked)
            # (3) 호출자가 준 콜백(= 엔티티 메서드). 예외를 내면 아래 UPDATE 는
            #     발행되지 않고 write_tx 가 커밋 없이 끝나 롤백된다.
            mutate(entity)

            # (4) 통짜 UPDATE. refresh_tokens 컬럼 5개 중 식별자를 뺀 4개를 전부 적는다.
            #     여기서 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다
            #     (복원은 하고 mutate 도 먹었는데 되쓰지 않으므로). 세 집합(테이블 컬럼 ·
            #     엔티티 필드 · 아래 `.values()` 키)이 어긋나는 순간은
            #     tests/unit/test_orm_conventions.py 의 드리프트 래칫이 잡는다.
            #
            #     이 테이블엔 `updated_at` 이 없다 — Hub/Node 의 U 가 그 한 컬럼만
            #     `func.now()` 로 예외 처리하던 자리가 여기엔 아예 없고, 네 컬럼 전부
            #     엔티티 값이다.
            row = (
                session.execute(
                    update(tokens)
                    .where(tokens.c.id == token_id)
                    .values(
                        member_id=entity.member_id,
                        expires_at=entity.expires_at,
                        revoked_at=entity.revoked_at,
                        created_at=entity.created_at,
                    )
                    .returning(*tokens.c)
                )
                .mappings()
                .first()
            )
            # (4-1) 오늘은 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 같은 `id` 라
            #     락이 잡힌 행은 반드시 갱신된다. 그래도 막는 이유는 두 술어 중 한쪽만
            #     손대는 것(예: 술어 추가)이 실제로 일어나는 변경이기 때문이다 — 그 순간
            #     여기가 0행이 되고, 방어가 없으면 (5)의 `RefreshToken(**None)` 이
            #     TypeError 로 터져 타입 있는 401 이 무번역 500 으로 열화한다.
            if row is None:
                raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)
        # (5) 갱신된 행으로 재구성해 반환.
        return self._refresh_token(row)
