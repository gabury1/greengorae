"""domain · Entity — 리프레시 토큰."""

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

        이 거절을 실제 보장으로 만드는 것은 둘이고, 자리가 갈려 있다:
          ① **이미 폐기됐으면 실패한다** — 그 판정을 이 메서드가 진다.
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
