"""domain · Entity — 허브.

현장 게이트웨이. 소속 노드들을 물고 서버와 통신하는 물리 허브다. 식별자로 추적되고
연결 상태·매장 귀속이 전이하므로 엔티티다.

**DTO 없이 응답으로 나간다** — `dashboard_router` 가 `Hub`·`list[Hub]`·
`HubWithNodesView` 를 그대로 싣는다. 필드를 더하는 것은 안전하지만 이름 변경·삭제는
API 파괴다(격자 §2).
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.reporting_device import ReportingDevice


class Hub(ReportingDevice, BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # heartbeat(hub_status) 주기 5분 × 3 — QoS0 heartbeat 한 번 유실에 깜빡이지 않도록
    # 최소 2주기 + 여유. 노드(90초)보다 훨씬 긴 이유는 보고가 그만큼 뜸하기 때문이다.
    OFFLINE_THRESHOLD_SECONDS: ClassVar[int] = 900

    id: UUID
    store_id: Optional[UUID] = None  # 프로비저닝 단계엔 매장 미배정 가능 → Optional
    name: str
    mac_address: str
    firmware_version: Optional[str] = None
    ip_address: Optional[str] = None
    status: DeviceStatus = DeviceStatus.PROVISIONING  # 등록 직후엔 아직 매장/노드 미확정 상태로 출발
    node_count: int = 0  # 소속 노드 수 — 목록 조회 시 채워진다 (BE6)
    last_seen_at: Optional[datetime] = None  # 미접속 허브는 None으로 온라인 판정 기준이 됨
    created_at: datetime
    updated_at: datetime

    # ── 생성 ──────────────────────────────────────────────────────────────

    @classmethod
    def provision(cls, *, mac_address: str, now: datetime) -> Hub:
        """허브가 처음 말을 걸었을 때 태어난다. **수신 중으로 시작한다.**

        연결 전이 아닌 이유는 **말을 걸었다는 것 자체가 살아 있다는 증거**이기 때문이다.
        최초 접속을 연결 전으로 두면 방금 보고한 허브가 죽은 것으로 보인다.

        이름·펌웨어는 아직 모른다 — MAC 을 이름 자리에 놓고 펌웨어는 `"unknown"` 이라고
        **적는다**("모른다"와 "값이 없다"를 구분한다). 멱등 생성이다.
        """
        return cls(
            id=uuid7(),
            name=mac_address,
            mac_address=mac_address,
            firmware_version="unknown",
            status=DeviceStatus.ONLINE,
            last_seen_at=now,
            created_at=now,
            updated_at=now,
        )

    # ── 질문 — 저장된 것과 보이는 것은 다르다 ────────────────────────────
    #
    # `effective_status`·`is_online` 은 `ReportingDevice` 가 진다(노드와 같은 판정).

    def is_registered(self) -> bool:
        """어느 매장에 등록된 상태인가."""
        return self.store_id is not None

    def belongs_to_store(self, store_id: UUID) -> bool:
        """이 매장 것인가. 미등록 허브는 어디에도 속하지 않는다."""
        return self.store_id is not None and self.store_id == store_id

    # ── 상태 변경 ─────────────────────────────────────────────────────────
    #
    # `mark_seen` 은 `ReportingDevice` 가 진다.

    def assign_to_store(self, store_id: UUID, *, name: str, now: datetime) -> None:
        """매장에 귀속시키고 이름을 붙인다.

        이름을 같이 받는 이유는 등록이 곧 "이 허브가 무엇인지 정하는" 순간이기 때문이다 —
        그 전까지 이름 자리에는 MAC 이 놓여 있다.

        Raises:
            AppException: 이미 다른 매장이 선점했으면 HUB_ALREADY_REGISTERED.
        """
        if self.is_registered():
            raise AppException(DeviceErrorCode.HUB_ALREADY_REGISTERED)
        self.store_id = store_id
        self.name = name
        self.updated_at = now

    def rename(self, name: str, *, now: datetime) -> None:
        """이름만 바꾼다. **등록 상태와 무관하다.**

        `assign_to_store` 는 등록되지 않은 허브만 받는다(`is_registered()` 를 거부).
        그래서 등록이 끝난 뒤에는 그 메서드로 이름을 못 바꾼다 — 전에는 저장소가
        `update_hub_name` 이라는 별도 문장을 들고 있어서 등록 여부와 무관하게 이름을
        바꿀 수 있었는데, 그 문장이 U 슬롯(= `assign_to_store` 콜백)으로 흡수되면서
        그 능력이 사라진다. 여기가 그 능력의 새 자리다.

        **오늘 호출자는 0이다.** 이름을 바꾸는 유일한 경로가 등록(`assign_to_store`)
        하나뿐이라서다. 그래도 남기는 이유는 위와 같다 — 능력이 사라진 것을 기록하지
        않으면 다음 사람이 "등록 후 이름 변경" 요구를 받았을 때 `assign_to_store` 의
        거부를 버그로 읽고 그 가드를 지운다(선례: `Aircon.register` 의 호출부 0 주석).
        PATCH 라우트가 생기면 U 의 mutate 콜백이 이것을 부른다.
        """
        self.name = name
        self.updated_at = now

    def release_from_store(self, *, now: datetime) -> None:
        """매장에서 떼어낸다. **멱등이다.**

        남의 매장 허브인지는 조회가 이미 걸렀고, 여기서 다시 거부하면 재시도가 500 이 된다.

        하위 노드↔에어컨 매핑을 먼저 끊는 것은 여러 엔티티에 걸쳐 서비스 몫이다.
        """
        self.store_id = None
        self.updated_at = now
