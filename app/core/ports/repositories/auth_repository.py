"""리프레시 토큰(`refresh_tokens`) 영속화를 위한 저장소 포트(계약).

정본 CRUD 슬롯 중 이 판에서 여는 것은 R(`find`) 하나와 U(`update`) 하나다. 나머지는
비운다 — **점유자 0인 슬롯을 선언하지 않는다**(다음 사람이 집어드는 함정이다):

- **C 비움** — 토큰 행은 혼자 태어나지 않는다. "같은 회원의 활성 토큰을 폐기하고 새
  행을 넣는다"가 한 트랜잭션이어야 하므로 생성 경로는 원자 `issue` 하나다. `create`
  를 열면 그 두 번째 생성 경로가 `uq_refresh_tokens_active_member` 를 두고 경쟁한다.
- **`find_by` 비움** — 후보는 `uq_refresh_tokens_active_member` 하나뿐인데 그것은
  `WHERE revoked_at is null` 이 붙은 **부분 유니크**라 술어 밖(폐기된 토큰)에서는
  member 당 여러 행이다. 즉 `find_by(member_id=…)` 는 단건 주장을 지지받지 못한다
  (`tests/unit/test_orm_conventions.py` 의 `_CONDITIONAL_UNIQUE_INDEXES` 가 이 인덱스를
  후보에서 빼는 것을 검사한다). 호출자도 없다.
- **`find_all` 비움 · D 비움** — 목록을 뽑는 코드도, 행을 지우는 코드도 없다.
  폐기는 삭제가 아니라 `revoked_at` 상태 전이다.

**매장 경계 인자가 없다.** `refresh_tokens` 는 매장에 안 매달린다(설계문서 규칙 4) —
"계약 통일"을 이유로 죽은 `store_id` 를 두면 *이 엔티티에 매장 경계가 있다*는 거짓
신호가 된다.

**정본은 `RefreshToken` 엔티티다 — `AuthRefreshToken` 이 아니다.**
`domain/models/auth/read_models.py` 의 `AuthRefreshToken` 은 같은 행을 네 필드로만
싣는 **읽기 모델**이다. `created_at` 이 없고(그래서 U 의 통짜 UPDATE 를 못 태운다)
판정 메서드도 없다. 이 포트가 그것을 주고받던 동안 엔티티 `RefreshToken` 의 프로덕션
호출부는 0이었고, 만료·폐기·소유자 대조 판정이 `logout_usecase`·`refresh_token_usecase`
에 원시 비교(`row.revoked_at is not None` 등)로 복제돼 있었다. 이 전환이 그 복제를
걷고 엔티티를 정본 자리로 돌려놓는다.
⚠️ 그 결과 `AuthRefreshToken` 은 **프로덕션 소비자가 0이 됐다**(세는 명령:
`grep -rn "AuthRefreshToken" --include=*.py app` — 남는 것은 재수출 표면과 이 주석뿐이다).
지우지 않은 이유는 그 재수출 표면(`ports/dto/auth.py` · `ports/dto/__init__.py` ·
`domain/models/auth/__init__.py` 의 `__all__`)이 동시에 도는 Member/Membership 갈래와
겹쳐서다. 그 사실은 **정의 자리**(`read_models.py` 의 `AuthRefreshToken` 바로 위)에
적어 뒀다 — 지우려는 사람이 먼저 보는 곳이 거기다.

구현체는 `PostgresAuthRepository`(outbound 어댑터).
"""

from collections.abc import Callable
from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.auth.refresh_token import RefreshToken

# DTO 정의는 ports/dto/auth.py로 이관됨(O3-0, move-only, §4-2/§8 precondition 3).
# 기존 소비자(`from app.core.ports.repositories.auth_repository import AuthMember` 등)가
# 그대로 동작하도록 여기서 재수출한다.
from app.core.ports.dto.auth import (
    AuthInvitation as AuthInvitation,
    AuthMember as AuthMember,
    AuthMembership as AuthMembership,
    AuthMembershipContext as AuthMembershipContext,
    AuthRefreshToken as AuthRefreshToken,
    AuthStore as AuthStore,
    MemberStatus as MemberStatus,
    MembershipStatus as MembershipStatus,
    OAuthProvider as OAuthProvider,
    StoreInvitationIssued as StoreInvitationIssued,
    StoreInvitationRevoked as StoreInvitationRevoked,
    StoreRole as StoreRole,
    StoreStatus as StoreStatus,
)


@runtime_checkable
class AuthRepository(Protocol):
    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def issue(self, token: RefreshToken) -> None:
        """리프레시 토큰을 발급한다 — 같은 회원의 활성 토큰 폐기 + 새 행 INSERT 를
        **한 트랜잭션**으로.

        **왜 C 슬롯이 아니라 원자인가.** "회원당 활성 토큰 1개"(부분 유니크
        `uq_refresh_tokens_active_member`)를 지키려면 선행 폐기 UPDATE 와 INSERT 가
        같은 트랜잭션에 있어야 한다. 폐기 호출 → 생성 호출 두 왕복으로 쪼개면 그 사이
        창에 동시 로그인이 끼어 활성 토큰이 2개가 되려다 유니크 위반으로 터진다.
        **호출자가 옛 행의 id 를 모른다**는 것도 이유다 — 알아야 U 로 표현할 수 있다.
        (반증된 옛 근거: "폐기 대상이 다중 행이라 U 로 못 감싼다"는 **틀렸다**. 위
        부분 유니크가 회원당 활성 1행으로 캡한다.)

        **`id` 를 엔티티가 들고 온다 — 이 레포에서 유일한 예외다.** 다른 11개 엔티티의
        팩토리는 식별자를 안에서 uuid7 로 만드는데 `RefreshToken.issue` 만 `id` 를
        인자로 받고 그 값이 uuid4 다. 이유는 그 값이 **JWT 페이로드의 `jti` 로 나가**
        발급된 토큰과 같아야 하기 때문이다 — 안에서 만들면 토큰에 실린 값과 저장된 값이
        갈리고 `RefreshToken.matches` 대조가 항상 실패한다(엔티티 docstring).

        선행 폐기 UPDATE 의 `revoked_at` 은 **새 토큰의 발급 시각**(`token.created_at`,
        앱 시계)이다 — 같은 컬럼을 두 시계로 갈라 놓지 않기 위해서다(clock 규약 §4 (c)).

        Returns:
            없다. 방금 넣은 행을 읽는 호출자가 0이다 — 세션 토큰쌍은 `TokenIssuer` 가
            만들고, 저장은 나중에 회전·폐기를 판정할 근거를 남기는 것뿐이다.
        """
        ...

    def rotate(self, old_id: UUID, new_token: RefreshToken) -> None:
        """지정한 선행 토큰을 CAS 로 폐기하고 새 토큰을 발급한다.

        `WHERE id = old_id AND revoked_at IS NULL` 조건부 UPDATE 의 rowcount 로
        재사용을 판정한다 — 조회 후 검사가 아니라 원자적 CAS 다. "먼저 조회해서 폐기
        여부를 판정한 뒤 UPDATE" 로 쪼개면 조회와 갱신 사이에 정확히 이 코드가 막으려는
        탈취 토큰 재사용 창이 다시 열린다.

        실패 시 새 행이 커밋되면 안 되므로 두 문장이 한 트랜잭션이다(예외가 나면
        `write_tx` 가 커밋 없이 끝난다).

        Raises:
            AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED): `old_id` 가 없거나
                이미 폐기됐으면(조건부 UPDATE 가 0행이면) — 탈취된 토큰의 재사용
                시도로 간주한다.
        """
        ...

    def ensure_dev_membership_context(self) -> AuthMembershipContext:
        """DEVELOPMENT TEST ONLY. Remove this dev seed path before production deployment.

        ⚠️ **이 자리는 미해결이다(설계문서 미해결 ④ · 배치표 `seed_dev_context`).**
        이름부터 성격까지 위 둘과 다르다: `refresh_tokens` 를 한 줄도 안 건드리면서
        `members`·`memberships`·`stores` 등 여러 테이블을 upsert 하는 **dev 시드**다.
        배치표가 `seed_dev_context()` 로 개명하되 "소속 포트 미정 → 미해결"로 남겨 뒀고,
        Member/Membership 포트가 아직 전환 전이라 옮길 목적지가 없다. 그래서 이 판에서는
        **개명도 이전도 하지 않고 여기 그대로 둔다** — 옮길 곳이 정해지기 전에 옮기면
        두 번 옮기게 되고, 개명만 먼저 하면 다음 사람이 "자리는 정해졌다"로 읽는다.
        더 무거운 쪽은 위치가 아니라 **U 가 앞으로 락으로 지킬 테이블을 auth 포트 뒤에서
        쓴다**는 것이다.

        Raises:
            RuntimeError: `dev_seed_fn`이 주입되지 않은 채(container를 거치지 않고)
                호출되면.
        """
        ...

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, token_id: UUID) -> Optional[RefreshToken]:
        """토큰 하나를 찾는다. 매장 경계 인자는 없다(매장에 안 매달린 엔티티).

        ⚠️ **폐기된 토큰도 그대로 반환한다.** `None` 은 "행 자체가 없다"만 뜻하고
        폐기 여부와 무관하다. 이 계약에 **재사용 탐지가 매달려 있다** —
        `RefreshTokenUsecase` 는 폐기된 행을 읽어야 `auth_token_reuse` security 로그를
        남기고 `AUTH_REFRESH_TOKEN_REVOKED` 를 준다. 여기 `revoked_at IS NULL` 술어를
        더하면 그 경로가 **조용히 `AUTH_TOKEN_INVALID`(위조)로 바뀌고 탐지 로그가
        사라진다.**

        복원은 **저장값 그대로**다. 표시 판정이나 관용 강하가 섞이면 U 의 통짜 UPDATE
        가 그 값을 DB 에 굳힌다.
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

        오늘 유일한 호출자는 `LogoutUsecase` 의 `lambda token: token.revoke(now=…)` 다.

        ⚠️ **DB 레벨 멱등 백스톱이 사라졌다 — "좁혔다"까지만 주장한다.**
        구 `revoke_refresh_token` 은 `revoked_at = coalesce(revoked_at, now())` 한
        문장이라 **어떤 호출자가 무엇을 하든** 최초 폐기 시각이 보존됐다(감사 로그가 그
        시각을 근거로 삼는다). U 로 오면서 그 보장은 두 겹으로 나뉜다:
          · **동시 폐기 경쟁은 (1)의 행 락이 닫는다.** 두 요청이 직렬화되고, 뒤에 온
            쪽은 (2)에서 `revoked_at` 이 이미 채워진 엔티티를 복원하므로
            `RefreshToken.revoke()` 의 `if self.revoked_at is None` 이 no-op 이 된다.
            이 부분은 오히려 강해졌다(구 코드는 락 없이 `coalesce` 에 기댔다).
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
        ⚠️ **오늘 그 반환을 읽는 호출자는 0이다.** `LogoutUsecase` 는 `{"logged_out": True}`
        만 돌려주고 갱신된 행을 안 본다. 그래도 `-> None` 으로 두지 않는 이유는 U 슬롯의
        반환형이 전 도메인 공통 계약이기 때문이다(설계문서 "반환형" 표).

        ⚠️ **0행 무음 계약의 소멸.** 구 `revoke_refresh_token` 은 rowcount 를 보지 않아
        대상이 없어도 조용히 성공했다. U 는 대상을 잠그므로 부재가 곧 실패다. 유일
        호출자인 로그아웃은 바로 앞에서 `find` 로 존재를 확인하고 이미 폐기된 토큰이면
        아예 부르지 않으므로, 부재가 도달하는 것은 그 사이에 행이 사라지는 창뿐이다 —
        **`refresh_tokens` 에서 행을 지우는 코드는 오늘 없다.** 세는 명령:
        `grep -rnE "RefreshTokenRow|refresh_tokens" app scripts migrations --include=*.py --include=*.sh`
        — 그 출력에 DELETE 가 있는지 본다. **부재를 직접
        grep 하지 않는다**: `delete(RefreshTokenRow` 로 좁히면 빈 출력이 돌아오는데, 그것이
        "지우는 코드가 없다" 인지 "행 클래스 이름이 바뀌어 명령이 썩었다" 인지 구별해 주지
        않는다(같은 병으로 실제 사고가 났다 — `telemetry_repository.create` docstring).
        그래서 이 예외는 도달 불가로 보되, 도달했을 때의 코드는 `find` 가 `None` 일 때와
        같은 `AUTH_TOKEN_INVALID` 로 맞춰 로그아웃의 wire 계약(401)을 보존한다.

        Raises:
            AppException(AuthErrorCode.AUTH_TOKEN_INVALID): 대상 행이 없을 때.
            그 밖: `mutate` 가 던진 도메인 예외는 그대로 올라가고 UPDATE 는 발행되지 않는다.
        """
        ...
