"""RefreshTokenRepository 포트의 Postgres 어댑터 — 리프레시 토큰 한 행.

포트가 정한 계약을 SQLAlchemy 표현식으로 이행한다. 업무 판정은 여기서 하지 않는다 —
무엇을 발급할지·폐기가 정당한지는 도메인(`RefreshToken` 전이)과 usecase 가 이미 걸었고,
이 파일이 하는 것은 행과 엔티티 사이의 변환·왕복, 그리고 슬롯 하나가 한 원자가 되게
잠그는 일뿐이다.

슬롯:
- 발급 `replace_active` · 회전 `rotate_active` — 폐기(U)와 삽입(C)을 한 경계 안에 둔다.
- C `create` — 새 토큰 행 INSERT 한 문장.
- R `find` · `find_all` — 단건 조회 · 회원 축 목록. 후자의 `revoked_at=None` 필터가
  발급 경로의 선행 폐기 대상을 고른다.
- U `update` — 폐기 전이. 회전의 CAS 도 이 슬롯의 락에 얹혀 있다(포트 docstring).
- `ensure_dev_membership_context` — dev 전용 시드 경로. `refresh_tokens` 를 한 줄도 안
  건드린다(포트 docstring 의 미해결).

주요 협력자:
- `session_factory` — container 소유의 단일 `sessionmaker`. 저장소가 세션을 스스로 만들면
  한 트랜잭션 안에서 여러 저장소가 따로 논다.
- `dev_seed_fn` — dev 전용 시드 구현(`dev_seed.ensure_dev_membership_context`)을 container
  가 콜러블로 주입한다. 이 저장소가 `dev_seed` 모듈을 top-level/지연 어느 쪽으로도 import
  하지 않게 하려는 것이다(어댑터가 다른 어댑터를 직접 부르지 않는다는 규율). 반대 방향은
  열려 있다 — `dev_seed` 쪽이 `session_context_select` 의 조인 SELECT·매퍼를 재사용한다.

세션 컨텍스트 조회(`find_first_store_session_context`·`find_session_context`)는 조회 포트
`SessionQueries` 의 구현(`postgres_session_queries.PostgresSessionQueries`)이 진다 —
독립성 계약이 파일 단위라 두 파일은 서로를 import 하지 않는다. 둘이 함께 쓰는 조인 SELECT
(`_membership_context_select`)와 행→값객체 매퍼(`_context`)는 접두사 없는 공유 모듈
`session_context_select` 에 산다.

공개 슬롯 하나 = `Session` 하나(open→flush→commit/rollback→close) — 슬롯=트랜잭션 경계를
유지한다. 쓰기 슬롯은 `write_tx()` 로 열고 읽기 슬롯은 `read_tx()`/`session_factory()`
로 연다 — 어느 헬퍼를 쓰는지가 곧 그 슬롯의 읽기/쓰기 구분이다(`read_tx` 는 커밋하지
않는다). R 슬롯 중 `find_all` 만 `read_tx()` 인 이유는 그 슬롯 docstring 에 있다.

조립 슬롯(`replace_active`·`rotate_active`)은 그 규칙의 **예외**다: 경계를 한 번만 열고
그 `Session` 을 `update`·`create` 에 `session=` 으로 물려준다. 그냥 부르면 둘이 각자 경계를
열어 **따로 커밋하고**, 그러면 폐기와 삽입이 갈려 INSERT 실패가 "선행 토큰은 폐기됐는데 새
토큰은 없는" 로그아웃으로 남는다. 합류가 저절로 안 되는 이유: `write_tx` 는 주변 세션이
있으면 얹히지만 **자기가 만든 세션은 `_ambient_session` 에 올리지 않는다**(세우는 것은
`SqlAlchemyUnitOfWork` 뿐이다) — 즉 자기 밑으로 경계를 전파하지 못한다. 그리고 운영
호출부는 `UnitOfWork` 밖이라 그 합류를 기대할 수도 없다.

그래서 그 둘은 `session: Optional[Session] = None` 을 받는다 — **포트에는 없는 인자다**
(`Session` 은 SQLAlchemy 타입이라 포트에 얹으면 코어로 샌다). 받으면 그 경계에 얹히고
커밋하지 않으며, 안 받으면 종전대로 자기 경계를 연다. 그 분기는 `_boundary()` 한 곳이 진다.
`find_all` 은 그 인자를 안 받는다 — 이유는 그 슬롯 docstring 의 NOTE 에 있다(후보 선정이라
합류가 필요 없고, 그 슬롯의 키워드 인자는 규약상 필터 어휘 전용이다).

NOTE **`refresh_tokens` 의 시각 두 컬럼은 앱 시계다**(clock 규약 §4 판정 (a)(b)(c) 전부
통과). `created_at` 은 C 가 엔티티의 발급 시각을 그대로 넣고, `revoked_at` 은 U 가 `mutate`
로 엔티티에 박힌 값을 되쓴다. 그 둘이 이 테이블의 시각 쓰기 자리 전부다. `func.now()` 로
되돌리면 한 컬럼이 두 시계로 갈린다((c) 위반). 쓰기 경로 목록의 정본은
`tests/unit/test_clock_injection_convention.py` 의 `_TIMESTAMP_WRITERS` 다.
"""

from contextlib import AbstractContextManager, nullcontext
from datetime import datetime
from collections.abc import Callable
from typing import Optional
from uuid import UUID

from sqlalchemy import (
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
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.auth.refresh_token import RefreshToken
from app.core.ports.contracts.session import SessionContextView
from app.core.ports.repositories.store_scope import UNSET, Unset


class PostgresRefreshTokenRepository:
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        dev_seed_fn: Callable[[sessionmaker[Session]], SessionContextView] | None = None,
    ):
        self.session_factory = session_factory
        self.dev_seed_fn = dev_seed_fn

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

    def _boundary(
        self,
        session: Optional[Session],
        opener: Callable[[sessionmaker[Session]], AbstractContextManager[Session]],
    ) -> AbstractContextManager[Session]:
        """조립이 넘긴 세션이 있으면 **그 경계에 얹히고**, 없으면 `opener` 로 자기 경계를 연다.

        얹히는 쪽은 `nullcontext` 다 — 커밋도 close 도 하지 않는다. 그 둘은 경계를 연 쪽,
        즉 조립 슬롯의 `write_tx` 가 진다. `opener` 를 인자로 받는 이유는 쓰기 슬롯과 읽기
        슬롯이 각각 `write_tx`·`read_tx` 를 써야 하기 때문이다(모듈 docstring).
        """
        if session is not None:
            return nullcontext(session)
        return opener(self.session_factory)

    def ensure_dev_membership_context(self) -> SessionContextView:
        """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment.

        dev 전용 seed 구현은 `dev_seed` 모듈에 있고, 저장소는 포트 계약(시그니처)만 유지한 채
        주입받은 `dev_seed_fn` 을 호출만 한다 — 그 모듈 자체를 import 하지 않는다(모듈
        docstring 의 주요 협력자).

        NOTE 이 메서드는 `refresh_tokens` 를 한 줄도 안 건드린다 — 소속 포트가 미정이라
        여기 남아 있는 것이다(포트 docstring 의 미해결).

        Raises:
            RuntimeError: `dev_seed_fn`이 주입되지 않은 채(container를 거치지 않고)
                호출되면.
        """
        if self.dev_seed_fn is None:
            raise RuntimeError(
                "ensure_dev_membership_context requires dev_seed_fn to be injected (see container.py)"
            )
        return self.dev_seed_fn(self.session_factory)

    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def replace_active(self, member_id: UUID, token: RefreshToken, *, now: datetime) -> RefreshToken:
        """계약은 포트에 있다. 여기서는 세 문장을 **한 경계 안에** 둔다는 것만 적는다.

        폐기는 엔티티 전이를 탄다(`RefreshToken.revoke` 의 멱등 가드) — `.values(revoked_at=…)`
        를 직접 발행하면 그 가드를 SQL 술어로 복제하게 된다.

        NOTE **원자성은 세션을 물려주는 것이 진다.** `write_tx` 를 한 번만 열고 그 세션을
        세 슬롯에 `session=` 으로 넘긴다. 그 인자를 빼면 셋이 각자 경계를 열어 따로 커밋하고,
        INSERT 실패가 "선행 토큰은 폐기됐는데 새 토큰은 없는" 로그아웃으로 남는다. 왜 합류가
        저절로 안 되는지는 모듈 docstring 에 있다.

        `write_tx` 는 주변 트랜잭션이 있으면 합류하므로, 이 슬롯이 경계를 **만들지** 여부는
        부르는 쪽 사정이다 — 없으면 여기가 경계고, 있으면 그 안의 한 구간이다.
        """
        with write_tx(self.session_factory) as session:
            for prior in self.find_all(member_id=member_id, revoked_at=None):
                self.update(prior.id, lambda entity: entity.revoke(now=now), session=session)
            return self.create(token, session=session)

    def rotate_active(self, old_token_id: UUID, token: RefreshToken, *, now: datetime) -> RefreshToken:
        """계약은 포트에 있다. 여기서는 두 문장을 **한 경계 안에** 둔다는 것만 적는다.

        `replace_active` 와 짝인데 전이가 다르다 — 이쪽은 `revoke_for_rotation` 이라 이미
        폐기된 행을 만나면 그 자리에서 던진다. 그 예외가 **이 슬롯이 연 경계**를 되감으므로
        새 행은 커밋되지 않는다. 그것이 재사용 거절의 값이다.

        세션을 물려주는 이유는 `replace_active` 의 NOTE 에 있다 — 이쪽은 폐기가 성공한
        **뒤** 삽입이 터지는 순서가 있어 그 대가가 그대로 드러난다.
        """
        with write_tx(self.session_factory) as session:
            self.update(old_token_id, lambda entity: entity.revoke_for_rotation(now=now), session=session)
            return self.create(token, session=session)

    def create(self, token: RefreshToken, *, session: Optional[Session] = None) -> RefreshToken:
        """새 토큰 행 INSERT + RETURNING → 그 행으로 재구성.

        **선행 폐기 UPDATE 가 여기 없다** — 그 판정은 엔티티 전이가 지고
        (`RefreshToken.revoke` / `.revoke_for_rotation`), 폐기와 이 INSERT 를 한 경계에 두는
        것은 조립 슬롯(`replace_active`·`rotate_active`)이 `session=` 으로 진다.

        `session=` 은 포트에 없는 인자다 — 근거는 모듈 docstring 에 있다.

        `.values()` 는 `refresh_tokens` 의 컬럼을 **전부** 적는다 — DB 가 정하는 컬럼이
        없다는 뜻이다. `created_at` 은 `server_default now()` 가 붙어 있지만 여기서 앱 시계
        값을 명시하므로 그 기본값에 닿지 않는다(clock 규약 §4: 이 컬럼은 (a) `now()` 와 직접
        비교되지 않고 (b) 정렬·커서에 안 얹히며 (c) 다른 쓰기 경로도 앱 시계다 — 읽는
        소비자를 찾지 못했다. 세는 명령:
        `grep -rn "refresh_tokens" --include=*.py app | grep -i created_at`).
        NOTE `server_default` 자체는 지우지 마라 — 그 컬럼은 NOT NULL 이고, 이 문장 밖에서
        행을 넣는 경로(psql·수동 시드)가 생기면 그때 필요하다.
        """
        tokens = RefreshTokenRow.__table__
        with self._boundary(session, write_tx) as active:
            row = (
                active.execute(
                    insert(tokens)
                    .values(
                        id=token.id,
                        member_id=token.member_id,
                        expires_at=token.expires_at,
                        revoked_at=token.revoked_at,
                        created_at=token.created_at,
                    )
                    .returning(*tokens.c)
                )
                .mappings()
                .one()
            )
        return self._refresh_token(row)

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, token_id: UUID, *, for_update: bool = False) -> Optional[RefreshToken]:
        """토큰 하나를 엔티티로 되찾는다. 없으면 `None`. 계약은 포트에 있다.

        NOTE **이 슬롯은 주변 트랜잭션에 합류하지 않는다** — `read_tx()` 가 아니라
        `session_factory()` 를 직접 연다. 그래서 `for_update=True` 로 잡은 락은 이 호출이
        끝나며 세션과 함께 풀린다. 오늘 켜는 호출부가 0이라 그 차이가 드러나는 자리는
        없지만, 켜려는 사람은 합류부터 봐야 한다(포트 docstring 의 두 번째 NOTE).
        """
        # NOTE `revoked_at IS NULL` 술어를 여기 더하지 마라 — 폐기된 토큰을 그대로
        #      돌려주는 것이 계약이고, 재사용 탐지(`RefreshTokenUsecase` 의
        #      `auth_token_reuse` security 로그)가 그것에 매달려 있다(포트 docstring).
        tokens = RefreshTokenRow.__table__
        statement = select(tokens).where(tokens.c.id == token_id)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 이 세션이 끝날 때까지 그 행을 쥔다(포트 docstring).
            statement = statement.with_for_update()
        with self.session_factory() as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)
            # 으로 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다. `.first()` 는 2행이
            # 나와도 첫 번째를 조용히 돌려주므로 주장이 깨져도 아무도 모른다.
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return self._refresh_token(row)

    def find_all(
        self,
        *,
        member_id: UUID,
        revoked_at: None | Unset = UNSET,
    ) -> list[RefreshToken]:
        """NOTE **`read_tx()` 다** — 세션 발급이 `UnitOfWork` 블록 안에서 이 슬롯을 부른다.

        UoW 세션이 커넥션을 쥔 뒤에 이 슬롯이 자기 세션을 열면 요청 하나가 커넥션을 둘
        동시에 쥐고, 동시 15요청이 각자 그러면 두 번째를 아무도 못 얻는다
        (풀 size 5 + overflow 10 · `pool_timeout` 30초). 합류하면 안 잡는다.

        정직하게 재둔다: **오늘 이 슬롯이 둘로 만들지는 않는다.** 그 블록의 첫 문장이라
        UoW 세션이 아직 커넥션을 안 쥐었고, 실측(2026-08-02)에서 세션 발급의 peak checkout
        은 1이었다. 합류시키는 이유는 그 성질이 **문장 순서에 매달리기** 때문이다 — 앞에
        합류하는 읽기를 하나 끼우면 조용히 둘이 된다. 실제로 그 모양인 자리가 초대 발급·소비
        둘이고, 재는 자리는 `tests/integration/test_dashboard_invitation_api_db.py` 의
        i18·i19 다. 형제 슬롯 `find` 는 합류하지 않는다 — 재발급 유스케이스가 UoW 밖에서
        부른다.

        NOTE **발급 조립(`replace_active`)은 이 슬롯을 자기 경계 안에서 부르지만 합류시키지
        않는다** — 형제 `create`·`update` 와 달리 `session=` 을 받지 않는다. 이 읽기는 폐기
        **후보**를 고르는 것이고, "회원당 활성 하나"를 실제로 지는 것은 부분 유니크 인덱스다
        (아래 술어 주석). 읽기와 쓰기 사이에 남이 활성 토큰을 끼워 넣으면 이 슬롯이 그것을
        놓치지만, 그때는 INSERT 가 그 인덱스에 걸려 조립 전체가 롤백된다 — 조용히 틀리지
        않는다. 커넥션도 둘이 되지 않는다: 이 호출이 조립의 첫 문장이라 조립의 세션이 아직
        커넥션을 안 쥐었다(위 계산과 같은 자리다).
        """
        # 3어휘 규약(`store_scope.py`): `UNSET` = 술어 없음, `None` = `IS NULL`.
        # 경계는 `member_id` 다 — 이 테이블에 매장 컬럼이 없다(포트 docstring).
        tokens = RefreshTokenRow.__table__
        statement = select(tokens).where(tokens.c.member_id == member_id)
        if revoked_at is None:
            # `uq_refresh_tokens_active_member` 의 `WHERE` 절과 **글자 그대로 같은** 술어다.
            # 그래서 이 조합의 결과는 0 아니면 1이고, 그 사실은 이 코드가 아니라 그 인덱스가
            # 진다. 만료 술어는 일부러 안 건다 — 만료된 활성 행도 그 부분 유니크 슬롯을
            # 차지하므로 발급 경로가 걷어야 한다(포트 docstring).
            statement = statement.where(tokens.c.revoked_at.is_(None))
        # 정렬은 발급 순서다. 부분 유니크 조합에서는 행이 최대 하나라 무의미하지만,
        # 필터를 안 건 호출(`revoked_at=UNSET`)에서 순서가 DB 임의값이 되지 않게 못박는다.
        statement = statement.order_by(tokens.c.created_at, tokens.c.id)
        with read_tx(self.session_factory) as session:
            rows = session.execute(statement).mappings().all()
        return [self._refresh_token(row) for row in rows]

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(
        self,
        token_id: UUID,
        mutate: Callable[[RefreshToken], None],
        *,
        session: Optional[Session] = None,
    ) -> RefreshToken:
        """NOTE 조립이 `session=` 을 넘기는 이유가 (1)의 락에도 있다 — 이 슬롯이 자기 경계를
        열면 그 락이 경계와 함께 풀려, 폐기와 뒤이은 삽입 사이에 남이 끼어들 창이 생긴다.
        """
        tokens = RefreshTokenRow.__table__
        with self._boundary(session, write_tx) as active:
            # (1) 대상 행을 잠근다. 매장 경계 arm 은 없다 — 이 테이블에 그 컬럼이 없고,
            #     refresh token 은 매장에 안 매달린다(설계문서 규칙 4).
            locked = (
                active.execute(select(tokens).where(tokens.c.id == token_id).with_for_update())
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(AuthErrorCode.AUTH_TOKEN_INVALID)

            # (2) 잠근 행 → 엔티티 복원. **저장값 그대로.**
            #     이 락이 폐기 멱등을 진다: 동시 폐기 두 요청이 직렬화되고, 뒤에 온 쪽은
            #     여기서 `revoked_at` 이 이미 채워진 엔티티를 복원하므로
            #     `RefreshToken.revoke()` 의 `if self.revoked_at is None` 이 no-op 이 된다
            #     → 최초 시각이 보존된다.
            #     같은 락이 회전의 CAS 도 진다 — "판정과 폐기 사이에 창이 없다"를, 잠근
            #     **뒤** 최신 커밋본으로 복원하는 이 순서가 준다(READ COMMITTED 에서
            #     `FOR UPDATE` 는 락을 얻은 뒤 다시 읽는다). 그래서 경쟁하는 회전 둘 중
            #     나중 것은 폐기된 엔티티를 보고 `revoke_for_rotation` 이 거절한다.
            #     NOTE 남은 창은 콜백이다(포트 docstring "좁혔다" 절). DB 에 CHECK 도
            #     트리거도 없다 — 확인하고 감수한 사실이다.
            entity = self._refresh_token(locked)
            # (3) 호출자가 준 콜백(= 엔티티 메서드). 예외를 내면 아래 UPDATE 는 발행되지
            #     않고, 이 세션을 연 경계가 커밋 없이 끝나 롤백된다.
            mutate(entity)

            # (4) 통짜 UPDATE. refresh_tokens 컬럼 5개 중 식별자를 뺀 4개를 전부 적는다.
            #     여기서 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다
            #     (복원은 하고 mutate 도 먹었는데 되쓰지 않으므로). 세 집합(테이블 컬럼 ·
            #     엔티티 필드 · 아래 `.values()` 키)이 어긋나는 순간은
            #     tests/unit/test_orm_conventions.py 의 드리프트 래칫이 잡는다.
            #
            #     이 테이블엔 `updated_at` 이 없다 — Hub/Node 의 U 가 그 한 컬럼만
            #     `func.now()` 로 예외 처리하는 자리가 여기엔 아예 없고, 네 컬럼 전부
            #     엔티티 값이다.
            row = (
                active.execute(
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
