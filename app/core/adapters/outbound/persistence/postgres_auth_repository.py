from collections.abc import Callable
from datetime import datetime
from typing import cast
from uuid import UUID

from sqlalchemy import (
    CursorResult,
    func,
    select,
    update,
)
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, AuthErrorCode
from app.core.adapters.outbound.persistence.orm.auth import (
    RefreshTokenRow,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.auth_repository import (
    AuthMembershipContext,
    AuthRefreshToken,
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

    공개 메서드:
    - `ensure_dev_membership_context` — dev 전용 시드 경로. 실제 구현(`dev_seed`
      모듈의 함수)은 이 저장소가 import하지 않는다 — container가 생성자로
      주입한 `dev_seed_fn` 콜러블을 호출만 한다. 이 저장소는 `dev_seed`가 무엇인지
      몰라도 되고(어댑터가 다른 어댑터를 아는 게 아니라 포트 뒤에서 협력하는 것), `dev_seed`
      쪽은 `auth_membership_context`의 `_membership_context_select`/`_context`를 그대로
      재사용한다(dev 전용 코드가 프로덕션 코드를 아는 방향 — 반대는 아니다).
    - `create_refresh_token` / `find_refresh_token` / `rotate_refresh_token` /
      `revoke_refresh_token` — refresh token 발급·조회·회전·폐기. 발급은 같은
      member의 기존 활성 토큰을 먼저 폐기(`revoked_at`)한 뒤 새 토큰을 넣는다.
      회전은 현재 토큰이 활성일 때만 성공하고(그렇지 않으면
      `AUTH_REFRESH_TOKEN_REVOKED`), 새 토큰을 넣는다. 폐기는 멱등이다
      (`coalesce`로 이미 폐기된 시각을 보존).

    메서드 하나 = `Session` 하나(open→flush→commit/rollback→close) — 메서드=트랜잭션
    경계를 유지한다. 생성자로 주입받은 `sessionmaker`를 사용한다.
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

    def ensure_dev_membership_context(self) -> AuthMembershipContext:
        """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment.

        dev 전용 seed 구현은 `dev_seed` 모듈에 있다(위치만 이동, 동작 동일). 저장소는
        포트 계약(시그니처)만 유지한 채 생성자로 주입받은 `dev_seed_fn`을 호출만 한다 —
        `dev_seed` 모듈 자체를 import하지 않는다(어댑터가 다른 어댑터를 직접 부르지
        않는다는 규율. 배선은 container가 한다).

        Raises:
            RuntimeError: `dev_seed_fn`이 주입되지 않은 채(container를 거치지 않고)
                호출되면.
        """
        if self._dev_seed_fn is None:
            raise RuntimeError(
                "ensure_dev_membership_context requires dev_seed_fn to be injected (see container.py)"
            )
        return self._dev_seed_fn(self.session_factory)

    def create_refresh_token(
        self,
        token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with write_tx(self.session_factory) as session:
            # D-auth 판정(잔류·원자성): "회원당 활성 refresh token은 1개" 불변식을
            # 지키려면 기존 활성 토큰 폐기와 새 토큰 INSERT가 한 트랜잭션 안에서
            # 함께 일어나야 한다. 이 결정을 도메인으로 올려 "폐기 호출 → 생성 호출"
            # 두 번의 저장소 왕복으로 쪼개면, 그 사이 창(window)에 동시 로그인 요청이
            # 끼어들어 활성 토큰이 2개가 될 수 있다(TOCTOU). 세션 하나 = 트랜잭션
            # 하나인 이 메서드 경계 안에서만 원자적으로 보장된다.
            session.execute(
                update(RefreshTokenRow)
                .where(
                    RefreshTokenRow.member_id == member_id,
                    RefreshTokenRow.revoked_at.is_(None),
                )
                .values(revoked_at=func.now())
            )
            entity = RefreshTokenRow(
                id=token_id,
                member_id=member_id,
                expires_at=expires_at,
            )
            session.add(entity)
            session.flush()
            token = self._refresh_token_from_entity(entity)
        return token

    def find_refresh_token(self, token_id: UUID) -> AuthRefreshToken | None:
        with self.session_factory() as session:
            entity = session.execute(
                select(RefreshTokenRow).where(RefreshTokenRow.id == token_id)
            ).scalar_one_or_none()
        return self._refresh_token_from_entity(entity) if entity is not None else None

    def rotate_refresh_token(
        self,
        current_token_id: UUID,
        next_token_id: UUID,
        member_id: UUID,
        expires_at: datetime,
    ) -> AuthRefreshToken:
        with write_tx(self.session_factory) as session:
            result = cast(
                CursorResult,
                session.execute(
                    update(RefreshTokenRow)
                    .where(
                        RefreshTokenRow.id == current_token_id,
                        RefreshTokenRow.revoked_at.is_(None),
                    )
                    .values(revoked_at=func.now())
                ),
            )
            if result.rowcount != 1:
                # D-device(D29) 대상 검토: AuthErrorCode는 채널 이름이 아니라 auth 바운디드
                # 컨텍스트 소유 코드다(domain.services.auth_service·application.auth.*가 이미
                # 같은 카탈로그를 도메인/애플리케이션 레이어에서 직접 쓴다) — DashboardErrorCode·
                # MobileErrorCode 같은 채널 어휘가 아니므로 이 자리는 대상에서 제외한다.
                #
                # D-auth 판정(잔류·원자성): `WHERE id = current_token_id AND revoked_at IS NULL`
                # 조건부 UPDATE + rowcount 검사는 토큰 재사용(탈취된 토큰의 재-rotate 시도)을
                # 잡는 원자적 CAS(compare-and-swap)다. "먼저 조회해서 폐기 여부를 판정한 뒤
                # UPDATE"로 도메인에 옮기면 조회와 갱신 사이에 경쟁 조건이 생겨, 정확히 이
                # 코드가 막으려는 재사용 공격 창이 다시 열린다.
                raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
            entity = RefreshTokenRow(
                id=next_token_id,
                member_id=member_id,
                expires_at=expires_at,
            )
            session.add(entity)
            session.flush()
            token = self._refresh_token_from_entity(entity)
        return token

    def revoke_refresh_token(self, token_id: UUID) -> None:
        # D-auth 판정(잔류·원자성): revoke는 멱등이어야 하고, "최초 폐기 시각"을
        # 보존해야 한다(감사 로그가 그 시각을 근거로 삼는다). coalesce로 이미 값이
        # 있으면 덮지 않는 것을 DB가 한 문장으로 보장한다. "먼저 읽어서 None이면
        # 쓴다"로 도메인에 옮기면 동시에 들어온 두 폐기 요청이 각자 None을 읽고
        # 둘 다 쓰면서 나중에 쓴 시각이 이겨버리는(최초 시각 유실) 경쟁이 생긴다.
        with write_tx(self.session_factory) as session:
            session.execute(
                update(RefreshTokenRow)
                .where(RefreshTokenRow.id == token_id)
                .values(revoked_at=func.coalesce(RefreshTokenRow.revoked_at, func.now()))
            )

    @staticmethod
    def _refresh_token_from_entity(entity: RefreshTokenRow) -> AuthRefreshToken:
        return AuthRefreshToken(
            id=entity.id,
            member_id=entity.member_id,
            expires_at=entity.expires_at,
            revoked_at=entity.revoked_at,
        )
