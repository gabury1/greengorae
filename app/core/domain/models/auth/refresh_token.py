"""domain · Entity — 리프레시 토큰.

발급된 리프레시 토큰 **한 장의 생사**를 추적한다. 토큰 문자열 자체는 서명되어 클라이언트가
들고 다니고, 서버는 그것이 지금도 유효한지 판정할 근거만 이 행으로 붙든다 — 서명은 "우리가
발급했다"를 증명할 뿐 "그 뒤에 로그아웃했는가"는 증명하지 못하기 때문이다. 값 제약은 품은
값이 지고, 이 타입은 만료·폐기 판정과 폐기 전이만 진다.

- 상태는 한 방향으로만 흐른다: 발급 → 폐기. **되살리는 전이는 없다**(그 사실을 메서드가
  없는 것으로 표현한다).
- 폐기 전이가 둘인 것은 멱등성이 갈리기 때문이다. `revoke` 는 조용히 멱등이고 최초 시각을
  보존한다(로그아웃 중복 호출을 흡수해야 하고, 감사 로그가 그 시각을 근거로 삼는다).
  `revoke_for_rotation` 은 반대로 이미 폐기된 토큰을 **거절한다** — 회전 경로에서 그 상황은
  탈취 정황이고, 조용히 흡수하면 그 정황이 표식 없이 사라진다(아래 유니크가 뒤에서 막더라도
  거절 이유는 무번역 500 이 된다).
- 만료 시각 산정(`now + ttl`)과 만료 판정을 한자리에 둔다. 둘이 갈리면 "언제까지 유효한가"의
  기준이 두 벌이 된다. TTL 값 자체는 정책이라 밖에서 받는다.
- 세 필드가 토큰 페이로드와 **두 벌로 존재한다**(`id`↔`jti` · `member_id`↔`sub` ·
  `expires_at`↔`exp`). 클레임 쪽 필드 이름은 외부 프로토콜에 실리므로 함부로 바꾸지 않는다.
- **`issue` 가 식별자를 인자로 받는다 — 이 레포에서 유일한 예외다.** 다른 엔티티의 팩토리는
  식별자를 안에서 만든다(Entity 부품 §4-2). 여기서 받는 이유는 이 값이 **JWT 페이로드의 `jti`
  로 나가** 발급된 토큰과 같아야 하기 때문이다. 안에서 만들면 토큰에 실린 값과 저장된 값이
  갈리고, 그러면 `matches` 대조가 항상 실패한다.
- **"회원당 활성 토큰 1개"는 여기서 지지 않는다.** 여러 행에 걸친 주장이라 한 인스턴스로는
  판정할 수 없고, 부분 유니크 `uq_refresh_tokens_active_member`(`WHERE revoked_at is null`)가
  DB 에서 진다. 이 타입의 판정은 "이 한 장이 지금 쓸 수 있는가"까지다.
- **동시 요청 사이의 경쟁도 여기서 안 진다.** 회전·로그아웃의 폐기 전이는 U 슬롯의
  `SELECT … FOR UPDATE` 안에서 도는데(잠근 뒤 저장값으로 복원 → 콜백 → 통짜 UPDATE),
  그 락이 경쟁을 직렬화하고 **여기 판정은 잠긴 뒤의 상태를 본다.** 그래서 위 두 전이의
  멱등/거절이 조회-후-검사가 아니라 실제 보장이 된다.
- 저장 매핑(`RefreshTokenRow`)과 짝이다. 한쪽에 필드를 더하고 다른 쪽을 두면 저장·복원 중
  한 방향이 조용히 빠진다.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.error import AppException, AuthErrorCode


class RefreshToken(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    id: UUID
    member_id: UUID
    expires_at: datetime
    # revoked_at: 만료 전 강제 폐기(로그아웃·회전) 시각. None이면 아직 폐기되지 않았다.
    revoked_at: Optional[datetime] = None
    created_at: datetime

    @classmethod
    def issue(
        cls,
        *,
        id: UUID,
        member_id: UUID,
        now: datetime,
        ttl: timedelta,
    ) -> RefreshToken:
        """새 리프레시 토큰을 세운다.

        만료 시각을 여기서 산정하는 이유는 판정(`is_expired`)과 같은 자리에 두기 위해서다.
        발급하는 쪽마다 `now + ttl` 을 각자 적으면 경로에 따라 기준이 갈린다.

        Args:
            id: 토큰 식별자. 토큰 페이로드의 `jti` 와 같은 값이어야 한다.
            member_id: 소유 회원. 페이로드의 `sub` 와 같은 값이어야 한다.
            now: 발급 시각. 만료 산정과 `created_at` 의 기준이 된다.
            ttl: 유효 기간. 정책값이라 호출자가 쥔다.
        Returns:
            폐기되지 않은 상태의 새 토큰.
        """
        return cls(
            id=id,
            member_id=member_id,
            expires_at=now + ttl,
            created_at=now,
        )

    def is_expired(self, now: datetime) -> bool:
        """유효 기간이 지났는가.

        만료 시각 정각은 만료로 친다 — 경계에서 유효하다고 보면 발급·검증의 시계가 조금만
        어긋나도 이미 죽은 토큰이 통과한다.

        Args:
            now: 판정 기준 시각.
        Returns:
            만료됐으면 True.
        """
        return self.expires_at <= now

    def is_revoked(self) -> bool:
        """폐기됐는가.

        Returns:
            로그아웃·회전으로 폐기됐으면 True.
        """
        return self.revoked_at is not None

    def is_usable(self, now: datetime) -> bool:
        """지금 이 토큰으로 세션을 이어도 되는가.

        폐기와 만료를 함께 본다 — 둘 중 하나만 확인하는 경로가 생기면 그 경로만 조용히
        느슨해진다.

        Args:
            now: 판정 기준 시각.
        Returns:
            폐기되지도 만료되지도 않았으면 True.
        """
        return not self.is_revoked() and not self.is_expired(now)

    def matches(self, *, token_id: UUID, member_id: UUID) -> bool:
        """제출된 토큰의 신원이 이 행과 일치하는가.

        서명 검증을 통과한 클레임이라도 저장된 것과 소유자가 어긋나면 위조·바꿔치기로 본다.
        클레임 타입을 인자로 받지 않고 원시값으로 받는 이유는, 이 타입이 포트 계약을 알면
        가장 안쪽이 경계 데이터에 묶이기 때문이다.

        Args:
            token_id: 제출된 토큰의 식별자(페이로드의 `jti`).
            member_id: 제출된 토큰의 소유자(페이로드의 `sub`).
        Returns:
            둘 다 일치하면 True.
        """
        return self.id == token_id and self.member_id == member_id

    def revoke(self, *, now: datetime) -> None:
        """이 토큰을 폐기한다. **되돌릴 수 없다.**

        이미 폐기됐으면 아무것도 하지 않는다 — 멱등이라 로그아웃을 중복 호출해도 안전하고,
        최초 폐기 시각이 나중 호출로 덮이지 않는다(감사 로그가 그 시각을 근거로 삼는다).

        발급 경로의 "선행 활성 토큰 걷기"도 이 전이를 쓴다. 그쪽은 거절할 이유가 없다 —
        걷을 대상을 `revoked_at IS NULL` 필터로 이미 골라 왔고, 그 사이에 남이 먼저
        폐기했다면 새 로그인을 막을 게 아니라 그냥 넘어가는 것이 맞다.

        Args:
            now: 폐기 시각. 이미 폐기된 토큰에는 반영되지 않는다.
        """
        if self.revoked_at is None:
            self.revoked_at = now

    def revoke_for_rotation(self, *, now: datetime) -> None:
        """회전에 밀려 폐기한다. **이미 폐기됐으면 거절한다** — `revoke` 와 갈리는 곳이 여기다.

        회전은 로그아웃과 멱등성 요구가 정반대다. 이미 폐기된 refresh 로 새 세션을 얻으려는
        시도는 **탈취 정황**이라 표식을 남기고 끊어야 한다.

        조용히 흡수해도 세션이 새어 나가지는 않는다 — 뒤에서 부분 유니크가 두 번째 활성 행을
        막는다. 대신 거절이 **무번역 500** 으로 바뀌고, 방어가 이 전이에서 DB 인덱스 한 겹으로
        준다. 재는 곳은 `test_postgres_refresh_token_repository_db` 의 동시 회전 그물이다.

        전에는 이 판정이 SQL 에 있었다 — 구 `RefreshTokenRepository.rotate` 의
        `WHERE id = :old AND revoked_at IS NULL` 조건부 UPDATE 와 `rowcount != 1` 검사.
        그 CAS 가 준 보장은 둘로 쪼개진다:
          ① **이미 폐기됐으면 실패한다** — 그 판정이 여기로 왔다.
          ② **판정과 폐기 사이에 창이 없다** — U 슬롯의 `SELECT … FOR UPDATE` 가 진다.
             경쟁하는 회전 둘은 그 락에서 직렬화되고, 뒤에 온 쪽은 락을 얻은 뒤 갱신된
             행으로 복원되므로 여기서 폐기된 상태를 본다. 조회-후-검사가 아니다.

        Args:
            now: 폐기 시각.
        Raises:
            AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED): 이미 폐기된 토큰이면.
        """
        if self.revoked_at is not None:
            raise AppException(AuthErrorCode.AUTH_REFRESH_TOKEN_REVOKED)
        self.revoked_at = now
