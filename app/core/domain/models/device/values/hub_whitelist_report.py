"""domain · Vo — 허브가 마지막으로 알려 온 화이트리스트 상태의 읽기용 렌즈."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class HubWhitelistReport(BaseModel):
    """허브 보고 원문에서 도메인이 읽는 값만 추린 스냅샷.

    필드 넷 모두 `None` 을 허용한다 — 허브가 그 값을 안 보냈거나(첫 배치 전), 보낸 값의
    타입이 기대와 다르면(펌웨어 버그·계약 밖 phase) 해당 필드만 `None` 이 된다. 그 필드
    하나가 이상하다고 나머지까지 버리지 않는다.
    """

    model_config = ConfigDict(frozen=True)

    capacity: Optional[int] = None
    phase: Optional[str] = None
    applied_addresses: Optional[tuple[str, ...]] = None
    error_stage: Optional[str] = None

    @classmethod
    def from_raw(cls, raw: Optional[dict[str, Any]]) -> "HubWhitelistReport":
        """`hubs.whitelist_report` 원문(dict 또는 아직 한 번도 안 온 `None`)에서 복원한다.

        `raw` 자체가 `None` 이면(허브가 한 번도 보고하지 않음) 네 필드 모두 `None` 이다.
        `raw` 가 dict 이지만 키가 없거나 값의 타입이 안 맞으면 **그 필드만** `None` 으로
        접는다 — 나머지 필드는 그대로 복원된다. `bool` 은 `int` 의 서브클래스라 `capacity`
        자리에 `true`/`false` 가 오면 의미가 없는 정수이므로 명시로 제외한다.
        """
        if raw is None:
            return cls()

        capacity = raw.get("capacity")
        if isinstance(capacity, bool) or not isinstance(capacity, int):
            capacity = None

        phase = raw.get("phase")
        if not isinstance(phase, str):
            phase = None

        applied_addresses_raw = raw.get("applied_addresses")
        applied_addresses: Optional[tuple[str, ...]]
        if isinstance(applied_addresses_raw, list) and all(
            isinstance(item, str) for item in applied_addresses_raw
        ):
            applied_addresses = tuple(applied_addresses_raw)
        else:
            applied_addresses = None

        error_stage = raw.get("error_stage")
        if not isinstance(error_stage, str):
            error_stage = None

        return cls(
            capacity=capacity,
            phase=phase,
            applied_addresses=applied_addresses,
            error_stage=error_stage,
        )
