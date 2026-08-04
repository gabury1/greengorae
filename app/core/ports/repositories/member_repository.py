"""Member 정본 포트 — 회원 한 사람의 되찾기·고치기·자연키 확보.

**엔티티 기준 포트다.** 전에는 같은 `members` 테이블을 채널 이름으로 나눈 포트가 둘이었다
(`MemberRepository` = 모바일 소셜 로그인, `AdminMemberRepository` = 대시보드). 포트가 채널을
알면 세 번째 채널이 같은 회원을 읽는 순간 세 번째 포트가 생긴다 — 포트는 "무엇을 하는가"를
말하지 "누가 부르는가"를 말하지 않는다.

열린 슬롯은 R·U 둘과 원자 `claim` 하나다. **C/find_by/find_all/D 는 비운다**:
  · C   — 회원이 생기는 **운영** 경로가 `claim`(oauth 자연키 get-or-create) 뿐이다.
          대시보드 회원 생성 창구는 501 로 닫혀 있다(`dashboard_router.create_dashboard_user`).
          ⚠️ **"유일한 생성 경로"는 아니다.** `members` 에 INSERT 하는 자리를 세는 명령:

              grep -rnE "insert into members|(pg_)?insert\\((members_t|members|MemberRow)\\)" \\
                   app/ scripts/ --include=*.py --include=*.sh

          그 출력의 줄마다 범주가 다르고, 범주별로 뜻이 다르다:
              운영       `postgres_member_repository.claim` (이 슬롯의 구현)
              dev 전용   `dev_seed.ensure_dev_membership_context` — 엔티티를 안 거치고
                         raw upsert 한다. container 가 무조건 배선한다(`dev_seed_fn=`).
              비-Python  `scripts/seed-live.sh` — 라이브 DB 에 psql 로 직접 INSERT 하고
                         어휘(`status`·`oauth_provider`)를 raw 문자열로 박는다.
              dead       없다(호출자 0이던 `PostgresAdminMemberRepository._insert` 는
                         2026-08-01 에 파일과 함께 사라졌다).
          이 슬롯이 지는 것은 **운영 경로의 단일성**이고, 엔티티 팩토리(`Member.register`)가
          불리는 것도 그 범주 안에서만 참이다.
  · find_by — `members` 의 무조건 UNIQUE 는 `uq_members_oauth_identity`
          (oauth_provider, oauth_subject) 뿐이다. 그 키로 **읽는** 자리를 세는 명령:

              grep -rn "oauth_subject ==" app/ --include=*.py

          그 출력에 나오는 자리는 이 슬롯의 점유자가 아니다 — 왜 아닌지가 각각 다르다:
              `postgres_member_repository.claim` 안 — 읽고 나서 쓰기가 붙는다. 슬롯으로
                  빼면 조회와 삽입 사이가 창이 되므로 원자 안에 남아야 한다.
              `postgres_admin_auth_repository.find_active_dashboard_admin_by_subject` —
                  **`Member` 엔티티를 안 돌려준다.** `DashboardSession` 값객체를 만들고
                  `is_platform_admin` · `usable_member` 를 술어로 함께 걸어 "세션을 줄
                  관리자인가"를 판정한다. 반환 타입이 다르니 정본 `find_by(**unique_key)
                  -> Member | None` 로는 못 접는다(접으면 그 술어들이 호출측으로 샌다).
          그래서 점유자 0이라 비운다 — "위반 0"이 아니라 "이 슬롯 모양인 것이 없다"다.
          `members.email` 에는 **UNIQUE 인덱스가 없다** — advisory lock + 검사로만 지킨다.
  · find_all — 목록은 조회 포트(`ports/queries/member_queries.MemberQueries.list_members`)다.
          정렬·필터·페이지네이션이 붙는다.
  · D   — 회원은 지우지 않는다. 정지(`suspend`)와 탈퇴가 상태 전이다.

`store_id` 인자가 없다 — 회원은 매장에 매달린 엔티티가 아니다(설계 규칙 4). 죽은
파라미터를 "계약 통일"로 두면 *이 엔티티에 매장 경계가 있다*는 거짓 신호가 된다.
"""

from typing import Callable, Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.member.member import Member


@runtime_checkable
class MemberRepository(Protocol):
    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def claim(self, member: Member) -> Member:
        """소셜 신원(provider, subject)으로 회원을 확보한다 — 없으면 넘겨받은 엔티티를 저장한다.

        **왜 원자인가.** 조회와 삽입을 두 문장으로 나누면 두 요청이 모두 `None` 을 읽고 둘 다
        INSERT 해 `uq_members_oauth_identity` 위반으로 500 이 난다. 여기서는
        `on_conflict_do_nothing` + 재조회로 진 쪽이 이미 만들어진 행을 읽는다.

        **엔티티를 받고 엔티티를 돌려준다.** 전에는 원시값 다섯 개를 받았는데, 그러려면 부르는
        쪽이 "이름이 없으면 기본값", "이메일은 정규화해서" 같은 회원 생성 규칙을 미리 적용해야
        했다 — 규칙이 응용 층과 저장소에 반씩 걸쳐 있었다. 이제 엔티티가 그 판정을 마친 상태로
        건너오고, 저장소는 찾고 저장하는 일만 한다.

        이미 아는 신원이면 **넘겨받은 엔티티는 버리고 저장된 회원을 돌려준다.** 그래서 호출측이
        만든 id·생성시각은 신규일 때만 쓰인다. 아는 신원에는 **아무것도 쓰지 않는다** — 전에는
        매 로그인마다 provider 가 준 이름·이메일을 `coalesce` 로 덮었고, 관리자가 대시보드에서
        고친 이름이 그 사람의 다음 로그인에 되돌아갔다.

        Args:
            member: 신규일 때 저장할 회원. 식별자·시각까지 이미 정해져 있다.
        Returns:
            저장돼 있던 회원, 또는 방금 저장한 회원.
        """
        ...

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, member_id: UUID) -> Optional[Member]:
        """회원 한 명을 저장값 그대로 되살린다.

        복원은 엄격하다 — 표시 판정이나 관용 강하를 섞지 않는다. 이 결과가 U 의 통짜 UPDATE
        입력이 되므로 읽기 전용 관용이 그대로 쓰기 파괴가 된다.

        Returns:
            없으면 None(예외를 던지지 않는다).
        """
        ...

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(self, member_id: UUID, mutate: Callable[[Member], None]) -> Member:
        """대상 행을 잠그고, 엔티티로 복원해 `mutate` 를 먹인 뒤, 통짜로 되쓴다.

        구 `update_member(member_id, fields: dict)` · `claim_email` · `suspend` 세 자리를
        하나로 모은다. "무엇을 바꿀 수 있나"는 이제 화이트리스트가 아니라 **엔티티 메서드의
        존재**가 정한다.

        **저장 시점 불변식 둘**을 mutate 전/후 스냅샷 비교로 같은 트랜잭션에서 건다. 둘 다
        한 행으로는 판정할 수 없어 엔티티가 질 수 없는 규칙이다:
          ① 이메일이 바뀌면 — 새 이메일로 `pg_advisory_xact_lock` 을 잡고 중복을 검사한다.
             `members.email` 에 UNIQUE 인덱스가 **없어서** DB 백스톱이 없고, 이 락이
             직렬화를 진다. **좁힌 것이지 닫은 것이 아니다** — 락을 안 잡는 쓰기
             (dev 전용 `dev_seed`, 비-Python `scripts/seed-live.sh`)가 남아 있다.
             남은 창과 세는 명령은 어댑터 `_ensure_save_invariants` 주석에 있다.
          ② 상태가 `suspended` 로 가면 — 이 회원이 어느 매장의 마지막 활성 owner 인지 센다.

        Raises:
            AppException: 대상 회원이 없으면 MemberErrorCode.DASHBOARD_USER_NOT_FOUND.
                (U 는 반드시 대상을 잠그므로 부재가 곧 실패다 — 구 계약의 `None` 반환이
                여기서 예외로 바뀐다.) 바꾸려는 이메일을 다른 회원이 쓰고 있으면
                MemberErrorCode.DASHBOARD_USER_EMAIL_TAKEN. 정지 전이가 어느 매장을 owner 0 으로
                만들면 MemberErrorCode.DASHBOARD_LAST_OWNER_FORBIDDEN. 그 밖에 `mutate` 가
                던지는 도메인 예외는 그대로 올라온다(전이 금지·프로필 길이 등).
        Returns:
            갱신된 행으로 재구성한 회원. `| None` 은 없다.
        """
        ...
