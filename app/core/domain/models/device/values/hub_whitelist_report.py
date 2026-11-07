"""domain · Vo — 허브가 마지막으로 알려 온 화이트리스트 상태의 읽기용 렌즈."""

from __future__ import annotations

from typing import Any, ClassVar, Optional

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

    # 허브가 저장까지 끝냈다고 볼 수 있는 phase. `restored` 는 재부팅 뒤 NVS 에서 되살린 목록으로,
    # 예전에 `applied_saved` 로 확정된 값이다.
    _SAVED_PHASES: ClassVar[frozenset[str]] = frozenset({"applied_saved", "restored"})

    @property
    def is_saved(self) -> bool:
        """허브가 지금 목록을 저장까지 끝낸 상태인가(`applied_saved`·`restored`)."""
        return self.phase in self._SAVED_PHASES

    @property
    def confirmed_revision(self) -> Optional[int]:
        """허브가 확정한 revision. 저장된 phase(`applied_saved`·`restored`)일 때만 저장된 revision 을 준다.

        `applied_revision` 은 쓰지 않는다. 저장이 실패해도 이미 새 값일 수 있어서다(펌웨어
        `docs/contracts/mqtt-transport.md`).
        """
        # HACK **화이트리스트 명령에는 ACK 가 없어서, 상태 보고를 ACK 로 대신 읽는다** — 서버는
        #   이 값 이하 revision 의 `SET_WHITELIST` 명령을 ACKED 로 끝낸다. `restored` 는 펌웨어
        #   계약상 요청 영수증이 아니지만(부팅 복원일 뿐), 저장된 revision 이 같으면 들어간 것으로 본다.
        #   **지금 두는 이유**: 진짜 ACK 는 화이트리스트가 `commands` 봉투의 명령 한 건으로 나가야
        #   생긴다(`command_sender.py` 의 발행 분기 HACK). 그때 이 길째로 걷어 낸다.
        return self.stored_revision if self.is_saved else None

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
