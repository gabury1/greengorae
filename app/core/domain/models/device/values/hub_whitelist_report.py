"""domain · Vo — 허브가 마지막으로 알려 온 화이트리스트 상태의 읽기용 렌즈."""

from __future__ import annotations

from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class HubWhitelistReport(BaseModel):
    """허브 보고 원문에서 도메인이 읽는 값만 추린 스냅샷.

    필드 다섯 모두 `None` 을 허용한다 — 허브가 그 값을 안 보냈거나(첫 배치 전), 보낸 값의
    타입이 기대와 다르면(펌웨어 버그·계약 밖 phase) 해당 필드만 `None` 이 된다. 그 필드
    하나가 이상하다고 나머지까지 버리지 않는다.
    """

    model_config = ConfigDict(frozen=True)

    capacity: Optional[int] = None
    phase: Optional[str] = None
    applied_addresses: Optional[tuple[str, ...]] = None
    error_stage: Optional[str] = None
    stored_revision: Optional[int] = None

    @property
    def confirmed_revision(self) -> Optional[int]:
        """허브가 확정한 revision. 저장까지 끝난 phase(`applied_saved`)일 때만 저장된 revision 을 준다.

        `applied_revision` 은 쓰지 않는다. 저장이 실패해도 이미 새 값일 수 있어서다(펌웨어
        `docs/contracts/mqtt-transport.md`). 화이트리스트 메시지에는 ACK 가 없어서, 서버는 이 값으로
        그 허브의 `SET_WHITELIST` 명령을 끝낸다.
        """
        return self.stored_revision if self.phase == "applied_saved" else None

    @classmethod
    def from_raw(cls, raw: Optional[dict[str, Any]]) -> "HubWhitelistReport":
        """`hubs.whitelist_report` 원문(dict 또는 아직 한 번도 안 온 `None`)에서 복원한다.

        `raw` 자체가 `None` 이면(허브가 한 번도 보고하지 않음) 다섯 필드 모두 `None` 이다.
        `raw` 가 dict 이지만 키가 없거나 값의 타입이 안 맞으면 **그 필드만** `None` 으로
        접는다 — 나머지 필드는 그대로 복원된다. `bool` 은 `int` 의 서브클래스라 `capacity`
        자리에 `true`/`false` 가 오면 의미가 없는 정수이므로 명시로 제외한다. `stored_revision` 도 같다.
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

        stored_revision = raw.get("stored_revision")
        if isinstance(stored_revision, bool) or not isinstance(stored_revision, int):
            stored_revision = None

        return cls(
            capacity=capacity,
            phase=phase,
            applied_addresses=applied_addresses,
            error_stage=error_stage,
            stored_revision=stored_revision,
        )
