"""MemberRepository 포트의 Postgres 어댑터 — 회원 한 사람.

`MemberRepository` 계약의 유일한 구현이다 — `members` 행을 엔티티로 되살리고 되쓰는 방법은
이 파일 하나뿐이다. 업무 판정은 하지 않는다: 무엇이 옳은지는 엔티티가, 여러 행에 걸친 규칙은
`_ensure_save_invariants` 가 같은 트랜잭션에서 검사하고, 나머지는 행↔엔티티 변환과 왕복이다.

주요 협력자
  · `session_factory` — container 소유의 단일 `sessionmaker`.
  · `membership_rules_service` — "마지막 owner" 판정의 정본. 조회는 아래 헬퍼가, 판정은 이
    서비스가 진다. 이 저장소가 인스턴스를 쥐고 헬퍼에 넘긴다(헬퍼는 상태를 안 쥔다).
  · `MemberRow` — `members` 저장 매핑. 이 파일 밖으로 나가지 않는다.
  · `membership_helpers` — 소속 조회·"마지막 owner" 방어. 멤버십 SQL 을 복제하지 않으려고
    같은 트랜잭션(session) 안에서 그쪽 함수를 쓴다. 저장소끼리는 서로 모른다(독립성 계약).

메서드 하나 = `Session` 하나(open → commit/rollback → close). 쓰기는 `write_tx()`, 읽기는
`read_tx()`/`session_factory()` 를 연다 — 어느 헬퍼를 쓰는지가 곧 그 메서드의 읽기/쓰기
구분이다(`read_tx` 는 커밋하지 않는다). R 슬롯 `find` 만 `read_tx()` 인 이유는 그 슬롯
docstring 에 있다 — `UnitOfWork` 블록 안에서 불리는 유일한 읽기라 커넥션을 두 번째로 잡지
않아야 한다.

이메일 중복은 `AppException(MemberErrorCode.*)` 를 이 저장소가 직접 던진다(전용 도메인
예외 타입을 거치지 않는다) — member 도메인이 소유하는 실패라 저장소가 직접 실어도 무방하다.
HTTP 로의 번역은 어댑터 경계(`app.common.error.error_handler`) 한 곳의 몫이다(Exception 부품 §7).
"""

from typing import Callable, Optional
from uuid import UUID

from sqlalchemy import and_, func, literal, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, MemberErrorCode
from app.core.adapters.outbound.persistence.support import membership_helpers
from app.core.adapters.outbound.persistence.orm.member import MemberRow
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.member.member import Member, MemberStatus
from app.core.domain.services.membership.membership_rules_service import MembershipRulesService
from app.core.ports.repositories.member_repository import MemberRepository


class PostgresMemberRepository(MemberRepository):
    def __init__(
        self,
        session_factory: sessionmaker[Session],
        membership_rules_service: MembershipRulesService,
    ):
        self.session_factory = session_factory
        self.membership_rules_service = membership_rules_service

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _member(row: RowMapping) -> Member:
        """행 → 엔티티. **저장값 그대로.**

        U 슬롯이 이 엔티티를 통짜로 되쓰므로, 여기서 표시 판정이나 관용 강하를 섞으면
        읽기 전용 관용이 그대로 쓰기 파괴가 된다.
        """
        return Member.model_validate(dict(row))

    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def claim(self, member: Member) -> Member:
        """소셜 신원으로 회원을 확보한다 — 없으면 넘겨받은 엔티티를 저장한다.

        **아는 신원이면 아무것도 쓰지 않는다** — `on_conflict_do_nothing` 이지
        `do_update` 가 아니다. 매 로그인마다 provider 값으로 이름·이메일을 덮으면 둘이 깨진다:
        관리자가 대시보드에서 고친 이름이 그 사람의 다음 로그인에 되돌아가고, 이 경로에는
        U 갈래(`_ensure_email_available`)와 달리 이메일 중복 검사가 없어 남의 이메일과 같은
        값이 조용히 들어간다(`members.email` 에 UNIQUE 인덱스가 없어 DB 도 안 막는다).
        회원 프로필은 우리 것이고, provider 는 신원 확인만 한다.
        """
        members = MemberRow.__table__
        with write_tx(self.session_factory) as session:
            # 이메일 단위 직렬화. 같은 사람이 동시에 두 번 로그인할 때 회원이 둘 생기는 것을 막는다.
            # 락 키에 lower() 를 유지하는 것은 값객체가 이미 정규화했더라도 키 계산을 한 가지
            # 형태로 못박아 두기 위해서다.
            if member.email is not None:
                self._lock_email_key(session, member.email.value)

            # ① 이미 아는 신원인가(재로그인). 있으면 넘겨받은 엔티티는 버리고 저장된 쪽을 쓴다.
            known = self._find_by_identity(session, member.oauth_provider.value, member.oauth_subject)
            if known is not None:
                return known

            # ② 처음 보는 신원 — 엔티티가 정한 값을 그대로 행에 옮긴다.
            #    `members` 17컬럼 전부를 적는다(`id`·시각까지 엔티티가 들고 온다). 드리프트
            #    래칫은 tests/unit/test_orm_conventions.py 의 `_ATOMIC_CREATE_SLOTS` 다 —
            #    컬럼이 하나 늘고 여기가 안 늘면 엔티티 값이 조용히 버려진다.
            inserted = (
                session.execute(
                    pg_insert(members)
                    .values(
                        id=member.id,
                        email=member.email.value if member.email else None,
                        name=member.name,
                        phone=member.phone.value if member.phone else None,
                        birthdate=member.birthdate,
                        gender=member.gender,
                        region=member.region,
                        oauth_provider=member.oauth_provider.value,
                        oauth_subject=member.oauth_subject,
                        is_platform_admin=member.is_platform_admin,
                        status=member.status.value,
                        withdrawn_at=member.withdrawn_at,
                        terms_agreed_at=member.terms_agreed_at,
                        privacy_agreed_at=member.privacy_agreed_at,
                        marketing_opt_in=member.marketing_opt_in,
                        created_at=member.created_at,
                        updated_at=member.updated_at,
                    )
                    # 이메일이 없는 신원(애플 비공개 릴레이 등)은 위 advisory lock 이 안 걸려
                    # 동시 삽입이 가능하다. 그 경합은 유니크 제약이 받아내고, 진 쪽은 ①로 되돌아가
                    # 이미 만들어진 행을 읽는다.
                    .on_conflict_do_nothing(index_elements=["oauth_provider", "oauth_subject"])
                    .returning(members.c.id)
                )
                .scalars()
                .first()
            )
            if inserted is None:
                return self._find_by_identity(session, member.oauth_provider.value, member.oauth_subject)
            return member

    @staticmethod
    def _find_by_identity(session, oauth_provider: str, oauth_subject: str) -> Optional[Member]:
        """(provider, subject) 로 저장된 회원을 엔티티로 되살린다.

        행 전체를 읽는다 — 엔티티를 세우려면 전 필드가 필요하기 때문이다. 같은 행이라 페이지를
        더 읽지 않으므로 컬럼 몇 개를 더 가져오는 값은 사실상 없다.

        `find_by` 슬롯으로 빼지 않은 이유: 이 읽기는 **뒤에 쓰기가 붙는다**(`claim` 의 INSERT).
        슬롯으로 나누면 읽기와 쓰기 사이가 창이 된다.
        """
        members = MemberRow.__table__
        row = (
            session.execute(
                select(members).where(
                    members.c.oauth_provider == oauth_provider,
                    members.c.oauth_subject == oauth_subject,
                )
            )
            .mappings()
            # `.one_or_none()` — `uq_members_oauth_identity`(조건 없는 전면 유니크)가
            # 단건을 보장한다. 그 보장이 무너지는 날 `.first()` 는 조용히 하나를 고른다.
            .one_or_none()
        )
        return None if row is None else PostgresMemberRepository._member(row)

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, member_id: UUID, *, for_update: bool = False) -> Optional[Member]:
        """회원 한 명을 저장값 그대로 되살린다. 없으면 `None`.

        NOTE **`read_tx()` 다** — 초대 소비 유스케이스가 `UnitOfWork` 블록 **안에서**
        이 슬롯을 부른다. 그 블록에서는 앞선 `StoreRepository.find` 가 이미 합류해 UoW
        세션이 커넥션을 쥔 뒤라, 여기서 자기 세션을 열면 요청 하나가 커넥션을 **둘 동시에**
        쥔다(2026-08-02 실측: 소비 한 번의 peak checkout 2 → 1). 동시 15요청이 각자
        그러면 두 번째를 아무도 못 얻는다(풀 size 5 + overflow 10 · `pool_timeout` 30초).
        재는 자리는 `tests/integration/test_dashboard_invitation_api_db.py` 의 i19 다.
        커밋은 어차피 없다. 같은 트랜잭션의 미커밋 값을 보게 되지만 그 자리에는 앞선
        쓰기가 없다(소비 유스케이스는 읽기 셋을 전부 쓰기 앞에 둔다).

        `for_update` 의 계약은 포트 docstring 이 진다 — 기본값은 잠그지 않고, 오늘 켜는
        호출부는 없다. 합류가 이 인자의 전제이기도 하다: 주변 `UnitOfWork` 가 없으면
        `read_tx` 가 자기 세션을 열고 그 자리에서 닫으므로 락이 곧바로 풀린다.
        """
        members = MemberRow.__table__
        statement = select(members).where(members.c.id == member_id)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 커밋까지 이 행을 쥔다(포트 docstring).
            statement = statement.with_for_update()
        with read_tx(self.session_factory) as session:
            row = (
                session.execute(statement)
                .mappings()
                # 단건을 반환형(`| None`)으로 주장하는 슬롯이고, 그 주장을 지지하는 것은
                # PK 유일성뿐이다.
                .one_or_none()
            )
        if row is None:
            return None
        return self._member(row)

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(self, member_id: UUID, mutate: Callable[[Member], None]) -> Member:
        """비관적 락 5단계. 무엇이 옳은지는 엔티티가, 여러 행에 걸친 규칙은 (4)가 판정한다.

        **"무엇을 바꿀 수 있나"가 이 파일에 없는 것이 계약이다.** 요청 필드를 화이트리스트로
        걸러 그대로 UPDATE 하면 필드 사이의 짝(`status`·`withdrawn_at` 처럼 함께 움직여야
        하는 둘)을 아무도 안 보게 되고, 한쪽만 들어온 요청이 다른 쪽을 조용히 어긋내
        **탈퇴가 되돌려지는** 모양이 된다. 그 매핑은 호출자(usecase)가 엔티티 메서드로 짜서
        `mutate` 로 건네고, 갈 수 없는 전이는 엔티티가 거부한다.
        """
        members = MemberRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                # (1) 대상 행을 잠근다. 매장 경계 arm 은 없다 — 회원은 매장에 매달린 엔티티가
                #     아니다(설계 규칙 4).
                locked = (
                    session.execute(select(members).where(members.c.id == member_id).with_for_update())
                    .mappings()
                    .one_or_none()
                )
                if locked is None:
                    raise AppException(MemberErrorCode.MEMBER_NOT_FOUND)

                # (2) 잠근 행 → 엔티티 복원. 저장값 그대로.
                entity = self._member(locked)
                # 저장 시점 불변식이 볼 "무엇이 바뀌었나"의 왼쪽 항. mutate 가 엔티티를
                # 제자리에서 고치므로(pydantic 대입) 사본을 먼저 떠 둬야 비교가 성립한다.
                before = entity.model_copy(deep=True)

                # (3) 호출자가 준 콜백. 예외를 내면 아래 UPDATE 는 발행되지 않고 write_tx 가
                #     커밋 없이 끝나 롤백된다.
                mutate(entity)

                # (4) 저장 시점 불변식 — 한 행으로는 판정할 수 없어 엔티티가 못 지는 규칙 둘.
                self._ensure_save_invariants(session, before=before, after=entity)

                # (5) 통짜 UPDATE + RETURNING. `members` 17컬럼 중 식별자를 뺀 16개를 전부
                #     적는다. 여기서 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다
                #     (복원은 하고 mutate 도 먹었는데 되쓰지 않으므로). 세 집합(테이블 컬럼 ·
                #     엔티티 필드 · 아래 `.values()` 키)이 어긋나는 순간은
                #     tests/unit/test_orm_conventions.py 의 드리프트 래칫이 잡는다.
                #
                #     시각 둘은 **엔티티 값**이다 — `members.created_at/updated_at` 은 이미
                #     앱 시계이고(`Member.register(now=…)` ← `SocialLoginUsecase`), 같은
                #     컬럼을 `claim` 도 엔티티 값으로 찍는다(clock 규약 §5).
                #     NOTE 위 드리프트 래칫은 **컬럼 유무만 본다** — `created_at=func.now()` 로
                #     바꿔도 키가 그대로라 래칫은 초록이다(2026-08-01 뮤테이션 실측: 전건
                #     초록이었다). *값이 어느 시계에서 왔는가*를 재는 그물을 세는 명령:
                #         grep -rn "keeps_created_at" tests/
                #     그 그물이 없으면 회원 PATCH 마다 `created_at` 이 리셋돼
                #     `postgres_member_queries.list_members` 의 `created_at desc, id desc`
                #     정렬이 뒤집힌다.
                row = (
                    session.execute(
                        update(members)
                        .where(members.c.id == member_id)
                        .values(
                            email=entity.email.value if entity.email else None,
                            name=entity.name,
                            phone=entity.phone.value if entity.phone else None,
                            birthdate=entity.birthdate,
                            gender=entity.gender,
                            region=entity.region,
                            oauth_provider=entity.oauth_provider.value,
                            # pending 계정은 이메일이 바뀌면 subject 도 따라간다 —
                            # 엔티티가 정한 값을 그대로 쓴다.
                            oauth_subject=entity.oauth_subject,
                            is_platform_admin=entity.is_platform_admin,
                            status=entity.status.value,
                            withdrawn_at=entity.withdrawn_at,
                            terms_agreed_at=entity.terms_agreed_at,
                            privacy_agreed_at=entity.privacy_agreed_at,
                            marketing_opt_in=entity.marketing_opt_in,
                            created_at=entity.created_at,
                            updated_at=entity.updated_at,
                        )
                        .returning(*members.c)
                    )
                    .mappings()
                    .first()
                )
                # (5-1) 오늘은 도달 불가다 — (1)의 락 술어와 (5)의 UPDATE 술어가 같은 `id` 라
                #     락이 잡힌 행은 반드시 갱신된다. 그래도 막는 이유는 두 술어 중 한쪽만
                #     손대는 것이 실제로 일어나는 변경이기 때문이다. 그 순간 여기가 0행이 되고,
                #     방어가 없으면 아래 복원이 TypeError 로 터져 타입 있는 404 가 무번역
                #     500 으로 열화한다.
                if row is None:
                    raise AppException(MemberErrorCode.MEMBER_NOT_FOUND)
        except IntegrityError as exc:
            raise AppException(MemberErrorCode.MEMBER_EMAIL_TAKEN) from exc
        # (6) 갱신된 행으로 재구성해 반환. 저장값 그대로다.
        return self._member(row)

    # ------------------------------------------------------------------ #
    # (4) 저장 시점 불변식                                                  #
    # ------------------------------------------------------------------ #

    def _ensure_save_invariants(self, session, *, before: Member, after: Member) -> None:
        """mutate 전/후 스냅샷을 비교해 **여러 행에 걸친 규칙**을 같은 트랜잭션에서 검사한다.

        엔티티가 못 지는 둘이다 — 하나는 다른 회원 전체를 봐야 알고, 하나는 그 회원의 소속과
        같은 매장의 다른 소속까지 세야 안다.

        시그니처에 안 나타나는 단계라 호출자는 이 검사의 존재를 모른다. 그것이 의도다 —
        mutate 를 짜는 쪽이 잊어도 걸린다.
        """
        # ① 이메일이 실제로 바뀔 때만 유일성을 확인한다. `members.email` 에는 UNIQUE 인덱스가
        #    **없어서**(2026-07-30 실측) DB 백스톱이 없고, 이 advisory lock + 검사가 직렬화를
        #    진다.
        #    NOTE **좁힌 것이지 닫은 것이 아니다.** 이 락은 같은 락 키를 잡는 쓰기들끼리만
        #    직렬화한다 — `members.email` 을 이 경로 밖에서 쓰는 자리를 세는 명령:
        #        grep -rnE "insert into members|(pg_)?insert\((members_t|members|MemberRow)\)" \
        #             app/ scripts/ --include=*.py --include=*.sh
        #    2026-08-01 기준 dev 전용(`dev_seed`)과 비-Python(`scripts/seed-live.sh`)이
        #    락 없이 이메일을 넣는다. 그 둘과 이 경로가 겹치면 중복 이메일이 남는다.
        #    진짜로 닫으려면 UNIQUE 인덱스(부분 인덱스: withdrawn_at is null)가 필요하고,
        #    그건 이 판의 범위 밖이다.
        if after.email is not None and after.email != before.email:
            self._lock_email_key(session, after.email.value)
            self._ensure_email_available(session, after.email.value, exclude_member_id=after.id)

        # ② 정지 전이가 어느 매장을 owner 0 으로 만드는지 — 다른 소속 전체를 세야 아는 규칙.
        #
        #    NOTE **wire code 가 걸린 자리다.** 이미 `status='suspended'` 이면서 어느 매장의
        #    유일한 활성 owner 소속을 가진 회원에게 `PATCH /dashboard/users/{id}`
        #    `{"status":"suspended"}` 나 `DELETE /dashboard/users/{id}` 를 걸면, 응답은
        #    409 `LAST_OWNER_FORBIDDEN` 이 아니라 409 `MEMBER_STATUS_TRANSITION_FORBIDDEN`
        #    이다. HTTP 상태는 같고 본문의 `code` 가 갈리며, 클라이언트가 그걸로 분기한다 —
        #    아래 술어를 손대면 무언(無言)으로 바뀌는 것이 이것이다.
        #
        #    **왜 전이 쪽 code 가 정본인가.**
        #    ⓐ LAST_OWNER 는 이 입력에서 **사실이 아니다.** 그 회원은 이미 정지 상태고,
        #       다시 정지해도 매장의 활성 owner 수는 한 명도 줄지 않는다 — 매장은 이미
        #       owner 를 잃은 뒤다. 그 code 의 뜻("이 조치가 매장을 owner 0 으로 만든다")이
        #       여기서는 거짓이다.
        #    ⓑ 마지막-owner 불변식은 *상태* 가 아니라 **전이** 에 관한 규칙이다. 아래 술어
        #       (`after is SUSPENDED and before is not SUSPENDED`)가 그 뜻을 그대로 쓴다.
        #       "이 회원이 마지막 owner 인가"와 "이 조치가 마지막 owner 를 없애는가"를 한
        #       검사로 뭉치면 현재 상태와 무관하게 발동해 ⓐ의 거짓말을 내보낸다.
        #    ⓒ 진짜 거절 사유는 전이 쪽이다. suspended → suspended 는 전이가 아니고
        #       (`Member._transition_to`: `target is self.status`), 그 판정의 소유자는
        #       엔티티다. 소유권과 무관하게 이 요청은 거절된다 — 갈리는 것은 거절 이유의
        #       이름이지 거절 여부가 아니다.
        #
        #    **순서는 슬롯 구조가 강제한다.** U 는 (3) `mutate(entity)` → (4) 이 함수 순서고,
        #    ④는 before/after 스냅샷을 **비교해야** 판정하므로 구조상 mutate 뒤일 수밖에
        #    없다. 그래서 mutate 안의 `member.suspend()` 가 먼저 터진다. ④를 mutate 앞으로
        #    끌면 비교할 after 가 없다.
        #
        #    **이미 정지된 회원에게 이 검사가 안 도는 것은 의도다.** 아래 술어의
        #    `before.status is not SUSPENDED` 가 그 뜻이다 — 정지→정지는 활성 owner 수를
        #    바꾸지 않으므로 셀 것이 없다. 그 교차를 고정하는 그물을 세는 명령:
        #        grep -rn "suspended_last_owner" tests/
        #    (PATCH·DELETE 두 경로를 각각 잰다 — 한쪽을 빼면 다른 쪽이 조용히 갈린다.)
        if after.status is MemberStatus.SUSPENDED and before.status is not MemberStatus.SUSPENDED:
            membership_helpers.ensure_member_not_last_owner(
                session,
                after.id,
                self.membership_rules_service,
            )

    @staticmethod
    def _ensure_email_available(
        session,
        email: str,
        exclude_member_id: Optional[UUID] = None,
    ) -> None:
        # withdrawn(탈퇴)된 회원의 이메일은 재사용 허용 → withdrawn_at is null 인 것만 충돌로 간주.
        # 자기 자신 수정 시 자기 행은 제외(exclude_member_id).
        conditions = [
            func.lower(MemberRow.email) == email,
            MemberRow.withdrawn_at.is_(None),
        ]
        if exclude_member_id is not None:
            conditions.append(MemberRow.id != exclude_member_id)
        exists = session.execute(select(literal(1)).where(and_(*conditions)).limit(1)).first()
        if exists is not None:
            raise AppException(MemberErrorCode.MEMBER_EMAIL_TAKEN)

    @staticmethod
    def _lock_email_key(session, email: str) -> None:
        # 트랜잭션 범위 advisory lock: 같은 이메일 문자열을 hashtext로 키화해, DB 유니크 제약이
        # 못 잡는 "동시 삽입 경쟁"을 애플리케이션 레벨에서 직렬화(검사+삽입을 원자적으로 만듦).
        session.execute(select(func.pg_advisory_xact_lock(func.hashtext(func.lower(email.strip())))))
