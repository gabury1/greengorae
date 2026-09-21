"""domain · Entity — 존 운영 모드 지시 한 건."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, model_validator

from app.core.domain.models.zone.enums.operation_mode import OperationMode


class ZoneOperationMode(BaseModel):
    """존 운영 모드 지시 한 건 — `id` 로 식별된다.

    한 인스턴스는 형제 행을 못 보므로 *"지금 어느 모드인가"* 는 여기서 답하지 않는다. 그
    판정은 목록 전체와 시각을 함께 받는 도메인 서비스가 진다(`ZoneModeService.resolve_mode`).
    """

    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 이 타입은 `cancel` 이 시각을 대입으로 저장하는데, 아래 불변식(타임존 필수)은
    # `model_validator(mode="after")` 라 **대입 때는 안 돈다** — 켜야 그 전이가 같은 방벽을
    # 다시 탄다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    id: UUID
    zone_id: UUID  # 지시가 걸린 존. 모드는 매장이 아니라 공간 단위다

    mode: OperationMode  # 어휘의 정본은 `OperationMode` — 저장 CHECK 가 거기서 조립된다

    effective_at: datetime  # 언제부터 효력인가 — 미래면 예약이다
    cancelled_at: datetime | None = None  # None 이면 살아 있는 지시다

    actor_member_id: UUID | None = None  # 누른 사람. 이관·시스템이 만든 행은 없다
    created_at: datetime  # 언제 지시했나 — 감사 축이라 늘 과거다

    @model_validator(mode="after")
    def validate_timezone_aware(self) -> ZoneOperationMode:
        """세 시각이 전부 aware 인지 본다 — naive 는 도메인에 안 들인다.

        **이 규칙만은 여기가 유일한 겹이다.** `mode` 는 저장 CHECK 가 함께 막지만
        타임존은 `timestamptz` 컬럼이 안 막는다 — naive 를 넣으면 서버 로컬시간 가정으로
        해석돼 *"언제부터 효력"* 이 흔들리고, 복귀 예약이 엉뚱한 시각에 발동한다
        (`ControlOverride.validate_override` 가 같은 근거로 같은 방벽을 든다).

        Raises:
            ValueError: 세 시각 중 하나라도 tzinfo 가 없으면.
        """
        if self.effective_at.tzinfo is None:
            raise ValueError("effective_at must be timezone-aware (naive datetime 금지)")
        if self.created_at.tzinfo is None:
            raise ValueError("created_at must be timezone-aware (naive datetime 금지)")
        if self.cancelled_at is not None and self.cancelled_at.tzinfo is None:
            raise ValueError("cancelled_at must be timezone-aware (naive datetime 금지)")
        return self

    # ── 상태 전이 — 취소 하나뿐이다 ────────────────────────────────────────
    #
    # **`cancelled_at` 을 저장하는 자리는 이 메서드뿐이다.** 저장소가
    # `values(cancelled_at=...)` 로 직접 UPDATE 하면 이미 취소된 행의 시각을 아무도 안 물은
    # 채 덮는다.

    def cancel(self, *, now: datetime) -> None:
        """이 지시를 무른다. 새 예약이 들어오면 살아 있는 미래 행이 이 길로 접힌다.

        안 무르면 지난 예약의 `auto` 가 나중에 발동한다 — 취소와 재예약이 같은 절차라 경로가
        하나로 남는다.

        **멱등이다** — 이미 취소된 행을 또 취소해도 조용히 지나가고 **처음 취소된 시각이
        남는다**. 덮으면 *"언제 취소됐나"* 를 못 읽는다. 거절로 바꾸지 않는 것은
        `Zone.deactivate` 와 같은 근거다: 사람이 화면에서 누르는 동작이라 더블클릭·새로고침으로
        같은 요청이 두 번 오고, 그때 두 번째가 실패로 보이면 첫 번째가 안 먹은 줄 알고 또
        누른다. 취소는 모드를 안 바꾼다 — 지시를 무르는 것이지 반대 모드로 미는 것이 아니다.

        Args:
            now: 취소 시각. 실제로 취소될 때만 `cancelled_at` 에 담긴다. aware 여야 한다.
        """
        if self.cancelled_at is not None:
            return
        self.cancelled_at = now
