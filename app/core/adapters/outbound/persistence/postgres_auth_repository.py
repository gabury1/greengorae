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
from app.core.adapters.outbound.persistence.member_clauses import usable_member
from app.core.adapters.outbound.persistence.orm.auth import (
    RefreshTokenRow,
)
from app.core.adapters.outbound.persistence.orm.member import (
    MemberRow,
    MembershipRow,
)
from app.core.adapters.outbound.persistence.orm.store import (
    StoreRow,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.auth_repository import (
    AuthMember,
    AuthMembership,
    AuthMembershipContext,
    AuthRefreshToken,
    AuthStore,
)


def _membership_context_select(member_id: UUID, store_id: UUID | None = None):
    """활성 멤버십 컨텍스트 조인 read(members+stores+memberships)를 Core select로.

    `find_active_membership_context_by_member_id(_and_store_id)`와
    `ensure_dev_membership_context`의 컨텍스트 확인 SELECT가 공유한다 —
    구 raw SQL(`from memberships mship join members m ... join stores s ...`)과
    동일한 조인/필터를 표현식으로 낸다. 세 엔티티를 통째로 select 하므로
    컬럼 label(문자열)이 필요 없고, `_context()` 매퍼가 orm 객체 속성으로 읽어
    문자열 키 정합성 리스크가 없다.
    `store_id`가 주어지면 특정 매장으로 좁힌다(구 `_and_store_id` 변형).
    """
    # 세 엔티티를 통째로 select 한다(컬럼 label 대신). 각 엔티티가 자기 네임스페이스를
    # 가지므로 id/store_id 이름 충돌이 없고, _context() 매퍼가 orm 객체 속성(member.id 등)으로
    # 읽어 문자열 키(row["member_id"]) 정합성 리스크를 제거한다.
    #
    # D-auth 판정 — 두 필터를 분리해서 근거를 따로 적는다(이전엔 뭉뚱그려
    # "행 폭증"이라 썼는데, 그건 membership 쪽에만 성립하고 member 쪽엔 성립하지
    # 않는다 — 아래에서 정정).
    #
    # ① membership.status == "active" — 잔류(질의조건, 행 폭증 실제로 성립).
    # 이 WHERE는 이미 `MembershipRow.member_id == member_id`로 특정 회원 한 명에
    # 묶여 있지만, 한 회원의 멤버십 row 개수는 아무것도 제한하지 않는다 — archived(과거)
    # 이력이 쌓이는 데다, 20260728_0001에서 `uq_memberships_active_member_one_store`를
    # 철거해 **활성 멤버십도 여러 개일 수 있다**(다점포 점주·겸직).
    # 그래서 이 필터를 빼고 order_by 없는 limit(1)에 맡기면 어느 row(활성인지 archived인지)가
    # 뽑힐지 결정 불능이다 — 도메인에서 다시 고르려면 그 이력 전체를 끌어와야 한다.
    # 활성이 둘 이상일 때 "어느 매장 세션인가"는 아래 order_by 가 정한다 — **가장 먼저 소속된
    # 매장**이다(은수 결정, 2026-07-28). 처음 들어간 곳이 그 사람의 주 매장이고, 겸직으로 매장이
    # 하나 늘었다고 기존 사용자의 로그인 기본 화면이 옮겨가면 안 된다.
    # 전에는 order_by 자체가 없어 같은 회원이 로그인할 때마다 다른 매장을 받을 수 있었다.
    # ⚠️ "여러 매장 중 무엇을 기본으로 할지"를 사용자가 고르게 할지는 아직 미결이다. 그때는
    # store_id 를 명시해 부르는 쪽(`..._and_store_id`)이 이미 있으니 그쪽으로 흐르면 된다.
    #
    # ② member.status == "active" + withdrawn_at IS NULL — 잔류(응답 계약),
    # "행 폭증" 근거는 틀렸다. 이 select는 `MemberRow.id == MembershipRow.member_id`로
    # 조인되고 그 member_id는 함수 인자로 고정된 값이며 MemberRow.id는 PK다 —
    # 그래서 이 필터를 빼도 매칭되는 member row는 정확히 1개다(실측:
    # status='suspended' member 하나를 넣고 필터 없이 조회해도 count=1, 행 폭증
    # 없음). 이 필터의 진짜 효과는 "그 1행이 non-active/withdrawn이면 컨텍스트를
    # None으로 만드는 것"이고, 그 판정은 이미
    # `app/core/domain/services/auth_service.py`의 `ensure_member_allowed`
    # (`ensure_session_context_allowed`가 호출, `auth_service.py:50`)에 동일하게
    # 있다 — 즉 이 SQL 필터는 도메인 판정과 완전히 중복이고, 지금 도메인 쪽
    # 분기는 SQL이 먼저 걸러버려서 죽은 코드다. 그런데도 SQL에서 못 빼는 이유는
    # 행 폭증이 아니라 **응답 code가 바뀌기 때문**이다: 이 필터가 있으면
    # `_membership_context_select`가 None을 내고 `ensure_session_context_allowed`가
    # `AUTH_MEMBERSHIP_NOT_FOUND`를 던진다. 필터를 빼서 도메인 쪽
    # `ensure_member_allowed`가 대신 걸리게 하면 같은 케이스가
    # `AUTH_MEMBER_NOT_ALLOWED`(403)로 바뀐다(실측:
    # 스크립트로 두 경로를 직접 실행해 두 error_code.name을 확인함) —
    # `error_handler.py`가 `error_code.name`을 응답 code 문자열로 그대로 실어
    # API 계약이 된다. 이 중복을 걷어내려면 응답 변경을 감수해야 하므로 이 작업
    # 범위에서는 필터를 남긴다(은수 판단 대기 — 아래 보고 참고).
    stmt = (
        select(MemberRow, StoreRow, MembershipRow)
        .select_from(
            MembershipRow.__table__.join(MemberRow.__table__, MemberRow.id == MembershipRow.member_id).join(
                StoreRow, StoreRow.id == MembershipRow.store_id
            )
        )
        .where(
            MembershipRow.member_id == member_id,
            MembershipRow.status == "active",
            usable_member(MemberRow),
        )
        .order_by(MembershipRow.created_at.asc(), MembershipRow.id.asc())
        .limit(1)
    )
    if store_id is not None:
        stmt = stmt.where(MembershipRow.store_id == store_id)
    return stmt


class PostgresAuthRepository:
    """인증 저장소 어댑터 — 활성 멤버십 컨텍스트 조회와 refresh token 수명주기를
    Postgres에 SQLAlchemy 표현식으로 구현한다(포트 `AuthRepository` 구현).

    공개 메서드:
    - `find_active_membership_context_by_member_id` /
      `find_active_membership_context_by_member_id_and_store_id` — members+stores+
      memberships 조인 read. 둘 다 모듈 레벨 `_membership_context_select()`를
      공유하고, `_context()`가 orm 엔티티 튜플을 포트 값객체
      `AuthMembershipContext`로 변환한다. `_and_store_id` 변형은 특정 매장으로
      좁힌다.
    - `ensure_dev_membership_context` — dev 전용 시드 경로. 실제 구현(`dev_seed`
      모듈의 함수)은 이 저장소가 import하지 않는다 — container가 생성자로
      주입한 `dev_seed_fn` 콜러블을 호출만 한다. 이 저장소는 `dev_seed`가 무엇인지
      몰라도 되고(어댑터가 다른 어댑터를 아는 게 아니라 포트 뒤에서 협력하는 것), `dev_seed`
      쪽은 이 모듈의 `_membership_context_select`/`_context`를 그대로 재사용한다
      (dev 전용 코드가 프로덕션 코드를 아는 방향 — 반대는 아니다).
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

    def find_active_membership_context_by_member_id(
        self,
        member_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(_membership_context_select(member_id)).first()
        return self._context(row) if row else None

    def find_active_membership_context_by_member_id_and_store_id(
        self,
        member_id: UUID,
        store_id: UUID,
    ) -> AuthMembershipContext | None:
        with self.session_factory() as session:
            row = session.execute(_membership_context_select(member_id, store_id)).first()
        return self._context(row) if row else None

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
    def _context(row) -> AuthMembershipContext:
        # row = (MemberOrm, StoreOrm, MembershipOrm) 튜플. 각 orm 엔티티 속성으로 읽어
        # 포트 값객체로 변환한다 — 오타는 속성접근이라 타입체커/런타임이 즉시 잡는다.
        member_orm, store_orm, membership_orm = row
        return AuthMembershipContext(
            member=AuthMember(
                id=member_orm.id,
                email=member_orm.email,
                name=member_orm.name,
                oauth_provider=member_orm.oauth_provider,
                status=member_orm.status,
                withdrawn_at=member_orm.withdrawn_at,
            ),
            store=AuthStore(
                id=store_orm.id,
                name=store_orm.name,
                address=store_orm.address,
                status=store_orm.status,
            ),
            membership=AuthMembership(
                id=membership_orm.id,
                member_id=membership_orm.member_id,
                store_id=membership_orm.store_id,
                store_role=membership_orm.store_role,
                status=membership_orm.status,
            ),
        )

    @staticmethod
    def _refresh_token_from_entity(entity: RefreshTokenRow) -> AuthRefreshToken:
        return AuthRefreshToken(
            id=entity.id,
            member_id=entity.member_id,
            expires_at=entity.expires_at,
            revoked_at=entity.revoked_at,
        )
