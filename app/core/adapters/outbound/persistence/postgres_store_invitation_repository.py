"""StoreInvitationRepository 포트의 Postgres 어댑터 — 매장 연결 키 한 행.

**2026-08-02: 원자 셋(`issue`·`revoke`·`redeem`)이 정본 4슬롯(C/R/R/U)이 됐다.**
조율(선행 폐기 → 발급 · 폐기 · 소비)은 여기 없다 — `UnitOfWork` 로 usecase 가 진다
(`application/membership/create_store_invitation_usecase.py` ·
`.../revoke_store_invitation_usecase.py` · `application/membership/redeem_store_invitation_usecase.py`).

**초대코드 해싱 시크릿을 더 이상 소유하지 않는다.** 포트 `find_by` 가 원본 키가 아니라
`code_hash` 를 받으므로 원본 → 해시 변환은 부르는 쪽 몫이고, 규칙 자체는 도메인이 쥔다
(`InviteCode.hashed`). 발급 쪽(usecase)과 소비 쪽
(usecase)이 **같은 함수·같은 시크릿**을 쓰지 않으면 발급한 키로 합류가 안 된다 — 예외도
로그도 없이 `AUTH_INVITE_INVALID` 만 나온다. 배선이 container 한 곳인 이유가 그것이다.

**업무 판정이 여기 없다.** 매장 연결 가능(`StoreStatus.is_connectable`), 초대의
폐기·사용·만료(`StoreInvitation.ensure_usable`), 회원 상태(`ensure_invitation_member_allowed`)는
전부 엔티티·enum·도메인 서비스가 지고 usecase 가 트랜잭션 안에서 태운다(매장 존재는
usecase 가 읽은 결과로 직접 `STORE_NOT_FOUND` 를 던진다). 전 판본은 그 규칙이
**세 벌**이었다(엔티티 · SELECT WHERE · 실패 진단 헬퍼) — 그중 둘은 시계까지 갈려 있었다.

⚠️ **딱 하나 남았다: 30초 재발급 쿨다운**(`_ensure_not_rate_limited`). 이 판정만 여기
남는 이유는 층이 아니라 **시계**다 — 술어가 `created_at > now() - 30s` 로 **DB 시계끼리**
비교하고, `created_at` 은 이 어댑터가 일부러 `.values()` 에서 뺀 컬럼이다(clock 규약 §6).
usecase 로 올리면 앱 시계로 비교하게 되어 skew 만큼 새거나 더 잡힌다 —
방향까지 실측돼 있다(아래 `create` 의 ⚠️).
"""

from datetime import timedelta
from typing import Callable, Optional
from uuid import UUID

from sqlalchemy import (
    func,
    insert,
    literal,
    select,
    update,
)
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, AuthErrorCode, MemberErrorCode
from app.core.adapters.outbound.persistence.orm.invitation import (
    StoreInvitationRow,
)
from app.core.adapters.outbound.persistence.orm.member import (
    MemberRow,
)
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.member.enums.store_role import StoreRole
from app.core.domain.models.member.store_invitation import InviteCodeHash, StoreInvitation
from app.core.ports.repositories.store_invitation_repository import StoreInvitationRepository
from app.core.ports.repositories.store_scope import UNSET, Unset

# 같은 매장 owner 연결 키를 연타 발급하지 못하게 하는 최소 간격.
_OWNER_INVITATION_COOLDOWN = timedelta(seconds=30)


class PostgresStoreInvitationRepository(StoreInvitationRepository):
    """container 소유의 단일 `sessionmaker` 를 주입받는다(다른 세션 저장소와 동형).

    쓰기 슬롯(`create`·`update`)은 `write_tx()` 로 열고, 읽기 슬롯(`find_by`·`find_all`)은
    `read_tx()` 로 연다 — 어느 헬퍼를 쓰는지가 곧 읽기/쓰기 구분이다(`read_tx` 는 커밋하지
    않는다).

    ⚠️ **둘 다 주변 `UnitOfWork` 세션에 합류한다**(persistence/write_tx.py).
    세 usecase 는 그 성질에 기대어 "열린 초대 폐기 + 발급", "소진 표시 + 소속 부여" 를 한
    트랜잭션에 둔다.

    **읽기가 `session_factory()` 를 직접 열면 안 되는 이유**(2026-08-02). UoW 세션이 이미
    커넥션을 쥔 뒤에 이 슬롯이 자기 세션을 열면 요청 하나가 **커넥션 둘을 동시에** 쥔다.
    엔진 풀은 size 5 + overflow 10 = 15(`app/common/container.py` 의 `create_engine`)이고
    `pool_timeout` 은 기본 30초라, 동시 15요청이 각자 UoW 커넥션을 쥐면 두 번째를 아무도
    못 얻어 전부 30초 뒤 `TimeoutError: QueuePool limit … reached` → 500 이 된다.

    ⚠️ **"UoW 안이면 무조건"이 아니다 — 재봤다.** `Session` 은 첫 문장에서야 커넥션을
    잡으므로, 블록의 **첫 문장**이 이 슬롯이면 빌렸다 돌려준 뒤에 UoW 가 잡아 동시 보유는
    1이다. 실제로 겹치는 것은 **합류하는 읽기·쓰기 뒤에 안 합류하는 읽기가 올 때**다.
    2026-08-02 실측(peak checkout):
        발급 `CreateStoreInvitationUsecase`  2 → 1   (`StoreRepository.find` 가 먼저 합류)
        소비 `RedeemStoreInvitationUsecase`  2 → 1   (같은 이유, `MemberRepository.find`)
        폐기 `RevokeStoreInvitationUsecase`  1 → 1   (읽기가 앞이라 원래 안 겹쳤다)
    그래도 두 슬롯 모두 합류시키는 이유는, 그 성질이 **문장 순서에 매달리면 안 되기**
    때문이다 — 읽기 하나를 뒤로 옮기는 변경이 조용히 커넥션을 둘로 만든다.
    재는 자리: `tests/integration/test_dashboard_invitation_api_db.py` 의 i18·i19.

    ⚠️ 합류의 대가는 **같은 트랜잭션이 방금 쓴 미커밋 값을 본다**는 것이다. 남의 미커밋은
    여전히 안 보인다(READ COMMITTED). 세 usecase 는 전부 **읽기가 쓰기보다 앞**이라 오늘은
    결과가 달라지지 않는다 — 쓰기 뒤로 읽기를 옮기는 변경을 할 때 이 문장을 다시 읽어라.

    `MemberRow` 를 **읽기**에 쓴다(`_attributable` 의 발급자 존재 확인). 남의 테이블이지만
    쓰지 않고, ORM 테이블은 독립성 계약 노드가 아니라 저장소 교차가 아니다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _invitation(row: RowMapping) -> StoreInvitation:
        """행 → 엔티티. **저장값 그대로, 엄격하게.**

        술어로 거르지 않고 세운다 — 폐기·사용·만료된 초대도 그대로 엔티티가 된다.
        "쓸 수 있나"는 `StoreInvitation.ensure_usable(now)` 가 지는 판정이고, 여기서
        걸러 버리면 그 규칙이 SQL 에 두 벌째로 생긴다(포트 `find_by` 의 ⚠️).
        """
        return StoreInvitation(**dict(row))

    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def create(self, invitation: StoreInvitation) -> StoreInvitation:
        """연결 키 한 행을 만든다. 구 `issue` 의 INSERT 부분이다.

        구 슬롯이 함께 지고 있던 "열린 초대 폐기"는 이제 usecase 가
        `find_all`(열림 필터) → `update(revoke)` 로 하고, 두 문장을 한 트랜잭션에 두는
        것은 `UnitOfWork` 가 한다.

        ⚠️ **동시 발급 경합은 429 다 — 500 이 아니다**(2026-08-02 정정).
        전 판본의 이 자리에 *"구 `issue` 도 그 경합에서 IntegrityError 를 그대로 냈다"* 고
        적혀 있었는데 **거짓이다.** 구 `issue` 는 메서드 **첫 문장**이
        `select stores.status where id = :store_id FOR UPDATE` 였고
        (`git show fc67b84:app/core/adapters/outbound/persistence/postgres_store_invitation_repository.py`),
        그 매장 행 뮤텍스가 쿨다운 검사 → 선행 폐기 → INSERT 전체를 매장 단위로
        직렬화했다. 그래서 뒤엣것은 락에서 기다렸다가 `_ensure_not_rate_limited` 에
        걸려 **429** 를 받았지, 유니크 위반에 닿을 수 없었다.

        조율이 usecase 로 올라가면서 그 락이 `StoreRepository.find`(잠그지 않는 R 슬롯)로
        바뀌었고, 그 순간 같은 매장 동시 발급 둘이 쿨다운을 나란히 통과해 뒤엣것이
        `uq_store_invitations_open_per_store_role` 에서 죽는 경로가 열렸다 —
        `IntegrityError` 는 앱 어디서도 번역되지 않아 포괄 핸들러가 **500** 으로 낸다
        (`app/common/error/error_handler.py` 의 `@app.exception_handler(Exception)`).

        **여기서 429 로 번역해 그 계약을 되돌린다.** 그 예외가 이 술어에서 나온다는 것은
        곧 "방금 다른 발급이 이 (매장, 역할) 자리를 채웠다" 이고, 30초 쿨다운이 말하는
        것과 같은 사실이다 — 구 판본이 락 뒤에서 내던 답과 같은 코드가 된다.

        고르지 **않은** 길: 매장 행 락을 usecase 로 되살리기. 그러려면 R 슬롯이 락을
        말해야 하는데(`find(..., for_update=True)`), 그것은 정본 6슬롯의 계약 변경이고
        "잠그고 아무것도 안 하는 호출"이 문법적으로 가능해져 락 수명이 포트에서 사라진다
        (`AirconRepository.delete` 의 같은 판단·은수 판단 대기). 그 길을 고르면 여기 번역은
        지워도 된다 — 대신 매장 단위 직렬화 비용이 돌아온다.

        Raises:
            AppException: 30초 쿨다운 안이면 MemberErrorCode.INVITATION_RATE_LIMITED.
                같은 (매장, 역할)에 열린 초대가 남아 부분 UNIQUE
                `uq_store_invitations_open_per_store_role` 이 걸릴 때도 **같은 코드**다
                (위 ⚠️). 부르는 쪽이 같은 트랜잭션에서 선행 폐기를 먼저 하면 도달하지
                않고, 남는 경로는 동시 발급 경합뿐이다.
            IntegrityError: 그 밖의 제약 위반은 번역하지 않고 그대로 전파한다.
        """
        rows = StoreInvitationRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                self._ensure_not_rate_limited(session, invitation.store_id)
                created_by_member_id = self._attributable(session, invitation.created_by_member_id)

                # ⚠️ `created_at` 을 **일부러 안 넣는다** — `server_default now()`(DB 시계)를
                # 받는다. C 슬롯이 엔티티를 받는 지금도 이 컬럼만은 엔티티 값으로 옮기지
                # 마라(clock 규약 §6).
                #
                # 함정: `StoreInvitation.issue()` 는 **이미 `created_at=now`(앱 시계)를 채워
                # 놓는다.** 엔티티가 들고 온 필드를 그대로 `.values()` 에 옮겨 적는 게
                # 자연스러운데, 그 순간 위 `_ensure_not_rate_limited` 의 쿨다운 술어
                # (DB 시계)가 앱-DB skew 만큼 어긋난다 — 앱 시계가 **뒤처지면** 행이 창에서
                # Δ만큼 일찍 빠져나가 owner 초대 스팸 스로틀이 30초를 못 채우고 샌다.
                # **앞서면** 반대로 30+Δ초 동안 잡혀 있다.
                # (2026-08-01 라이브 Postgres 실측: 앱 −5s → 26초에 통과, 앱 +5s → 32초에도 거절.)
                # 비교 대상과 같은 시계로 찍혀야 한다. 규약 정본: app/common/clock.py
                #
                # 나머지 8컬럼은 전부 엔티티 값이다 — 드리프트 래칫
                # (`tests/unit/test_orm_conventions.py` 의 `_CANON_CRUD_ADAPTERS` C 대조)이 이 키
                # 집합을 테이블 컬럼과 맞댄다. `revoked_at`·`used_at` 은 갓 발급된 초대에선
                # `None` 이지만 **이름을 적어 둔다** — 안 적으면 그 두 컬럼이 검사 범위 밖이 된다.
                row = (
                    session.execute(
                        insert(rows)
                        .values(
                            id=invitation.id,
                            store_id=invitation.store_id,
                            code_hash=invitation.code_hash.value,
                            invite_role=invitation.invite_role.value,
                            expires_at=invitation.expires_at,
                            revoked_at=invitation.revoked_at,
                            used_at=invitation.used_at,
                            created_by_member_id=created_by_member_id,
                        )
                        .returning(*rows.c)
                    )
                    .mappings()
                    .first()
                )
        except IntegrityError as exc:
            # 동시 발급 경합 — 위 ⚠️. 구 `issue` 의 매장 행 락이 내던 429 를 되돌린다.
            # 다른 제약(전면 UNIQUE `code_hash` 등)은 번역하지 않는다.
            if "uq_store_invitations_open_per_store_role" in str(exc.orig):
                raise AppException(MemberErrorCode.INVITATION_RATE_LIMITED) from exc
            raise
        # 입력 엔티티가 아니라 RETURNING 행으로 재구성해 돌려준다 — `created_at` 이 DB 값이라
        # 그 차이가 실재하고, `created_by_member_id` 는 `_attributable` 이 낮췄을 수 있다.
        return self._invitation(row)

    @staticmethod
    def _ensure_not_rate_limited(session: Session, store_id: UUID) -> None:
        """같은 매장 owner 연결 키의 연타 발급을 막는다 — **DB 시계끼리** 비교한다.

        쿨다운 비교는 `created_at`(server_default now() = DB 시계)과 같은 시계로 —
        앱 호스트 시계와 섞으면 clock skew 로 rate limit 이 죽거나 계속 걸린다.
        revoked/used 행도 윈도우 안이면 카운트한다(폐기-재발급 스팸도 스로틀).

        이 판정이 usecase 로 안 올라간 이유가 그것이다 — 층이 아니라 시계다. 올리려면
        `created_at` 을 앱 시계로 옮겨야 하는데 그건 `create` 의 ⚠️ 가 막는 자리다.
        """
        rows = StoreInvitationRow.__table__
        recent = session.execute(
            select(literal(1))
            .select_from(rows)
            .where(
                rows.c.store_id == store_id,
                rows.c.invite_role == StoreRole.OWNER.value,
                # `now() - make_interval(secs => 30)` 과 등가 — DB now() 에서 쿨다운만큼
                # 뺀 임계시각. bind 되는 timedelta 를 psycopg 가 interval 로 보낸다.
                rows.c.created_at > func.now() - literal(_OWNER_INVITATION_COOLDOWN),
            )
            .limit(1)
        ).first()
        if recent is not None:
            raise AppException(MemberErrorCode.INVITATION_RATE_LIMITED)

    @staticmethod
    def _attributable(session: Session, created_by_member_id: UUID | None) -> UUID | None:
        """발급자 귀속을 저장 가능한 값으로 낮춘다.

        attribution 은 있으면 좋은 값 — 세션의 member 가 members 에 없으면(삭제/dev 엣지)
        FK 위반으로 500 나는 대신 null 로 낮춘다. 발급 자체는 막지 않는다.

        **엔티티 필드를 그대로 INSERT 하면 이 완충이 사라진다** — 그래서 `.values()` 로
        가기 전에 여기를 한 번 거친다. 이것이 저장 관심사인 이유: 판정이 아니라 **FK 라는
        저장 제약을 피하는 낮춤**이고, 어기면 도메인 실패가 아니라 500 이 나온다.
        """
        if created_by_member_id is None:
            return None
        members = MemberRow.__table__
        member_exists = session.execute(
            select(literal(1)).select_from(members).where(members.c.id == created_by_member_id).limit(1)
        ).first()
        return created_by_member_id if member_exists is not None else None

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find_by(self, *, code_hash: InviteCodeHash) -> Optional[StoreInvitation]:
        """해시로 초대를 찾는다. 없으면 `None`. **원본 키가 아니라 해시를 받는다.**"""
        rows = StoreInvitationRow.__table__
        with read_tx(self.session_factory) as session:
            # `.one_or_none()` — `uq_store_invitations_code_hash`(조건 없는 전면 유니크,
            # NOT NULL 컬럼)가 단건을 보장한다. `.first()` 는 그 보장이 무너진 날 두 행 중
            # 아무거나 조용히 돌려주고 반환형의 `| None` 이 거짓말이 된다.
            row = (
                session.execute(select(rows).where(rows.c.code_hash == code_hash.value))
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        return self._invitation(row)

    def find_all(
        self,
        *,
        store_id: UUID,
        invite_role: StoreRole | Unset = UNSET,
        used_at: None | Unset = UNSET,
        revoked_at: None | Unset = UNSET,
    ) -> list[StoreInvitation]:
        """그 매장의 초대. 선택 필터 셋은 3어휘 규약(`store_scope.py`)을 그대로 쓴다.

        `used_at=None, revoked_at=None` 조합이 부분 UNIQUE
        `uq_store_invitations_open_per_store_role` 의 `WHERE` 절과 **글자 그대로 같다** —
        그래서 `invite_role` 까지 주면 결과는 0 아니면 1이다(타입은 `list` 지만 그 사실은
        DB 제약이 진다).

        ⚠️ **만료 축은 없다.** `expires_at` 필터를 두면 "쓸 수 있나"의 일부가 SQL 로
        내려간다 — 그 판정과 경계(`<=`)는 `StoreInvitation.is_expired(now)` 것이고,
        재발급(만료된 열린 행도 걷는다)과 폐기(만료된 것은 안 센다)의 차이는 SQL 두
        문장이 아니라 **호출부의 `is_expired` 한 줄**로 표현된다.
        """
        rows = StoreInvitationRow.__table__
        # 경계는 기본값이 없다 — 생략이 곧 fail-open 이라 부르는 쪽이 **말해야** 한다.
        criteria = [rows.c.store_id == store_id]
        if invite_role is not UNSET:
            criteria.append(rows.c.invite_role == invite_role.value)
        # `UNSET`(술어 없음)과 `None`(SQL NULL)은 다른 뜻이다. 이 두 축은 `IS NULL` 만
        # 말할 수 있고(포트 docstring), 그래서 `is not UNSET` 이면 곧 `None` 이다.
        if used_at is not UNSET:
            criteria.append(rows.c.used_at.is_(None))
        if revoked_at is not UNSET:
            criteria.append(rows.c.revoked_at.is_(None))
        with read_tx(self.session_factory) as session:
            found = (
                session.execute(select(rows).where(*criteria).order_by(rows.c.created_at)).mappings().all()
            )
        return [self._invitation(row) for row in found]

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(
        self,
        invitation_id: UUID,
        mutate: Callable[[StoreInvitation], None],
    ) -> StoreInvitation:
        """비관적 락 5단계. 무엇이 옳은지는 엔티티가 판정한다."""
        rows = StoreInvitationRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 대상 행을 잠근다. **매장 경계 arm 이 없다** — 이 슬롯이 받는 id 는
            #     `find_all`/`find_by` 가 이미 경계를 확정하고 준 값이다.
            locked = (
                session.execute(select(rows).where(rows.c.id == invitation_id).with_for_update())
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)

            # (2) 잠근 행 → 엔티티 복원. **저장값 그대로.**
            entity = self._invitation(locked)
            # (3) 호출자가 준 콜백(= 엔티티 메서드). `revoke(now)` 는 멱등 가드를,
            #     `use(now)` 는 `ensure_usable` 을 **잠긴 행 위에서** 다시 건다 — 그래서
            #     "읽고 나서 쓰기까지" 사이에 다른 소비가 끼어들 창이 없다. 예외가 나면
            #     아래 UPDATE 는 발행되지 않는다.
            mutate(entity)

            # (4) 통짜 UPDATE. **식별자를 뺀 저장 컬럼 전부**를 적는다(개수를 여기 적지
            #     않는다 — 마이그레이션이 컬럼을 더하면 산문이 먼저 낡는다). 여기서 빠진
            #     컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다. 드리프트 래칫은
            #     tests/unit/test_orm_conventions.py 의
            #     `test_whole_row_update_names_every_column_but_the_identifier`.
            #
            #     ⚠️ **부분 UPDATE 를 통짜로 바꾸는 자리라 되감기를 확인했다.** 구
            #     `revoke`/`redeem` 은 각각 `revoked_at`·`used_at` 한 칸만 SET 했다.
            #     통짜로 바꾸면 그 사이 남이 쓴 값을 되감을 수 있는데, (1)에서 그 행을
            #     `FOR UPDATE` 로 잡으므로 잡힌 동안 다른 트랜잭션의 UPDATE 는 대기한다 —
            #     되감을 값 자체가 생기지 않는다. `store_invitations` 로 가는 쓰기가 어디
            #     있는지 세는 명령(출력에서 `insert`/`update` 를 내는 줄을 찾아라):
            #         grep -rnE "StoreInvitationRow|store_invitations" app scripts migrations \
            #              --include=*.py --include=*.sh
            #
            #     ⚠️ `revoked_at`·`used_at` 이 **앱 시계**가 된다(엔티티가 정한 값). 구
            #     문장들은 `func.now()`(DB 시계)였다. 성립 근거는 폐기 쓰기 경로가 하나로
            #     합쳐졌다는 것 — clock 규약 §6 의 `store_invitations` 문단과 래칫
            #     `_TIMESTAMP_WRITERS["store_invitations"]` 가 그 목록의 정본이다.
            #     `created_at` 은 (2)에서 복원한 저장값을 그대로 되쓴다 — 값이 안 바뀌고,
            #     그래서 30초 쿨다운이 비교하는 DB 시계 값이 앱 시계로 갈리지 않는다.
            row = (
                session.execute(
                    update(rows)
                    .where(rows.c.id == invitation_id)
                    .values(
                        store_id=entity.store_id,
                        code_hash=entity.code_hash.value,
                        invite_role=entity.invite_role.value,
                        expires_at=entity.expires_at,
                        revoked_at=entity.revoked_at,
                        used_at=entity.used_at,
                        created_by_member_id=entity.created_by_member_id,
                        created_at=entity.created_at,
                    )
                    .returning(*rows.c)
                )
                .mappings()
                .first()
            )
            # (4-1) 오늘은 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 `id` 로 같아
            #     잠근 행은 반드시 갱신된다. 그래도 막는 이유는 (5)의 `_invitation(None)`
            #     이 TypeError 로 터져 타입 있는 실패가 무번역 500 으로 열화하는 것을
            #     원치 않기 때문이다(Hub·Membership 선례).
            if row is None:
                raise AppException(AuthErrorCode.AUTH_INVITE_INVALID)
        # (5) 갱신된 행으로 재구성해 반환. 저장값 그대로다.
        return self._invitation(row)
