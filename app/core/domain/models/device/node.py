"""domain · Entity — 노드.

센서/액추에이터 단위. 특정 에어컨·허브에 매여 존별 온도 제어의 말단이 된다.
식별자로 추적되고 연결 상태·에어컨 귀속이 전이하므로 엔티티다.

⚠️ **에어컨 하나에 살아있는 노드는 타입별 하나다.** 저장 제약
`uq_nodes_active_aircon_type`(부분 UNIQUE — `aircon_id is not null and status in
('ONLINE','PROVISIONING')`)이 그것을 강제한다. 여러 행에 걸친 규칙이라 한 인스턴스로는
판정할 수 없고, 경쟁 조건이라 DB 가 지는 것이 맞다.
다만 **앱 어디에도 이 규칙이 서술돼 있지 않아** 위반이 그대로 500 으로 나가고 있었다
(격자 G-2) — 지금은 저장소가 `AIRCON_NODE_SLOT_TAKEN` 으로 번역한다.

⚠️ **이 타입은 지금 DTO 없이 응답으로 나간다** — `dashboard_router` 에서 `list[Node]` 를
그대로 싣는 핸들러(에어컨 미배정 노드 목록)와 `HubWithNodesView`·`AirconWithNodesView` 가
그 자리다. `setpoint_offset`·`install_note` 같은 내부 필드까지 함께 나간다. 필드를 더하는
것은 안전하지만 이름 변경·삭제는 API 파괴다(격자 §2).
"""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device import offline_policy


class Node(BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 🔴 이 타입은 상태를 대입으로 바꾼다(`mark_seen`·`pair_with`·`unpair`) — 끄면 그 대입이
    #    검증을 건너뛰어, UUID 자리에 문자열이 앉은 채 응답으로 나간다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 이보다 오래 조용하면 끊긴 것으로 **본다**(저장값은 그대로).
    # 센서 리포트 주기 30초 × 3. 허브(900초)보다 훨씬 짧은 것은 보고가 그만큼 잦기 때문이다.
    OFFLINE_THRESHOLD_SECONDS: ClassVar[int] = 90

    # 센서 보고 주기의 허용 범위 (최소, 최대) 초.
    # 아래는 노드·네트워크 과부하, 위는 제어에 쓸 만큼 신선하지 않은 선이다.
    # 이 범위가 DTO 와 `node_config_service` 에 **2벌**로 있었다(격자 §4) — 한쪽만 고치면
    # 같은 위반이 422 와 AppException 으로 갈린다.
    REPORT_INTERVAL_LIMITS: ClassVar[tuple[int, int]] = (5, 3600)

    id: UUID
    aircon_id: Optional[UUID] = None  # 아직 에어컨에 매핑 안 된 노드 허용 → Optional
    hub_id: UUID
    name: Optional[str] = None
    mac_address: str
    node_type: NodeType
    firmware_version: str
    install_location: Optional[str] = None
    install_note: Optional[str] = None
    setpoint_offset: float = 0.0  # TG-159: 존(센서)별 목표온도 오프셋(℃). base setpoint에 가산. 기본 0=무회귀
    status: DeviceStatus = DeviceStatus.PROVISIONING  # Hub와 동일하게 등록 초기 상태
    last_seen_at: Optional[datetime] = None
    created_at: datetime
    updated_at: datetime

    # ── 생성 ──────────────────────────────────────────────────────────────

    @classmethod
    def provision(
        cls,
        *,
        hub_id: UUID,
        mac_address: str,
        node_type: NodeType | str,
        now: datetime,
    ) -> Node:
        """노드가 처음 보고했을 때 태어난다. **수신 중으로 시작한다.**

        `Hub.provision` 과 같은 근거다 — 보고가 왔다는 것 자체가 살아 있다는 증거다.

        상위 허브를 **반드시** 받는다. 소속 허브가 없는 노드는 어느 매장 것인지도 모르는
        고아가 되므로 태어날 수 없다(그 존재 확인은 조회가 필요해 도메인 서비스 몫이다).

        Args:
            hub_id: 소속 허브.
            mac_address: 노드가 스스로 쓰는 주소.
            node_type: 센서인지 IR 인지.
            now: 최초 보고 시각.
        Returns:
            수신 중이고 아직 에어컨에 물리지 않은 새 노드.
        """
        return cls(
            id=uuid7(),
            hub_id=hub_id,
            mac_address=mac_address,
            node_type=NodeType(node_type),
            firmware_version="unknown",
            status=DeviceStatus.ONLINE,
            last_seen_at=now,
            created_at=now,
            updated_at=now,
        )

    # ── 설정 값 규칙 ──────────────────────────────────────────────────────

    @classmethod
    def ensure_report_interval(cls, seconds: int) -> int:
        """센서 보고 주기가 허용 범위인지 확인하고 그대로 돌려준다.

        인스턴스가 없어도 물을 수 있게 클래스 메서드로 둔다 — 설정 명령을 만드는 쪽은
        값만 들고 있고 노드를 조회하지 않는다.

        Args:
            seconds: 요청된 보고 주기(초).
        Returns:
            같은 값. 통과했다는 사실만 알린다.
        Raises:
            AppException: 범위 밖이면 DeviceErrorCode.INTERVAL_OUT_OF_RANGE.
        """
        minimum, maximum = cls.REPORT_INTERVAL_LIMITS
        if not (minimum <= seconds <= maximum):
            raise AppException(DeviceErrorCode.INTERVAL_OUT_OF_RANGE)
        return seconds

    # ── 연결 상태 — 저장된 것과 보이는 것은 다르다 ────────────────────────

    def effective_status(self, now: datetime) -> DeviceStatus | str:
        """**표시용** 상태를 낸다. 저장값은 건드리지 않는다.

        🔴 이 결과를 `status` 에 담으면 안 된다. 저장소가 그렇게 하고 있었고(격자 G-4),
        그 엔티티를 받아 쓰기에 재사용하는 순간 `OFFLINE` 이 DB 로 되돌아 써진다.
        **물어보되 담지 않는다.**

        Args:
            now: 판정 시각.
        Returns:
            수신 중이라 적혀 있어도 임계를 넘게 조용했으면 `OFFLINE`, 아니면 저장값.
        """
        return offline_policy.effective_status(
            status=self.status,
            last_seen_at=self.last_seen_at,
            created_at=self.created_at,
            now=now,
            threshold_seconds=self.OFFLINE_THRESHOLD_SECONDS,
        )

    def is_online(self, now: datetime) -> bool:
        """지금 살아 있다고 볼 수 있나."""
        return self.effective_status(now) == DeviceStatus.ONLINE

    def mark_seen(self, *, now: datetime) -> None:
        """보고를 받았다 — 수신 중으로 되돌리고 마지막 수신 시각을 갱신한다."""
        self.status = DeviceStatus.ONLINE
        self.last_seen_at = now
        self.updated_at = now

    # ── 종류 ──────────────────────────────────────────────────────────────

    def is_type(self, node_type: NodeType | str) -> bool:
        """제 타입인가. 온도센서 슬롯에 제어노드를 붙이는 오배선을 막는 판정이다.

        문자열로 물어도 같게 답한다 — 저장소·DTO 가 아직 raw 문자열을 넘긴다.
        """
        return self.node_type == node_type

    # ── 에어컨 귀속 ───────────────────────────────────────────────────────

    def is_paired(self) -> bool:
        """어느 에어컨에든 물려 있나."""
        return self.aircon_id is not None

    def is_paired_with(self, aircon_id: UUID) -> bool:
        """이 에어컨에 물려 있나.

        같은 판정이 `pairing_service` 와 `node_service` 에 **2벌**로 있었다(격자 §4).
        """
        return self.aircon_id is not None and self.aircon_id == aircon_id

    def pair_with(self, aircon_id: UUID, *, now: datetime) -> None:
        """에어컨에 물린다.

        같은 에어컨으로의 재페어링은 **멱등 허용**이다 — 같은 결과를 요청한 것이라
        에러가 아니고, 거부하면 재시도가 500 이 된다.

        ⚠️ 여기서 지지 않는 것: 그 에어컨이 같은 매장인지(허브를 거쳐야 안다), 그 타입
        슬롯이 이미 찼는지(여러 행에 걸치므로 DB 가 진다). 둘 다 한 인스턴스로는 답이
        안 나온다.

        Args:
            aircon_id: 물릴 에어컨.
            now: 페어링 시각.
        Raises:
            AppException: 이미 **다른** 에어컨에 물려 있으면
                DeviceErrorCode.NODE_ALREADY_PAIRED.
        """
        if self.is_paired() and not self.is_paired_with(aircon_id):
            raise AppException(DeviceErrorCode.NODE_ALREADY_PAIRED)
        self.aircon_id = aircon_id
        self.updated_at = now

    def unpair(self, *, now: datetime) -> None:
        """에어컨에서 떼어낸다. **멱등이다**(`Hub.release_from_store` 와 같은 근거).

        Args:
            now: 해제 시각.
        """
        self.aircon_id = None
        self.updated_at = now
