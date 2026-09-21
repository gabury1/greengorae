"""domain · Entity — 노드."""

from __future__ import annotations

from datetime import datetime
from typing import ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.device.reporting_device import ReportingDevice


class Node(ReportingDevice, BaseModel):
    # 둘 다 pydantic 기본이 off다. 끄면 기본값과 대입이 검증을 건너뛴다.
    # 이 타입은 상태를 대입으로 바꾼다(`mark_seen`·`pair_with`·`unpair`) — 끄면 그 대입이
    # 검증을 건너뛰어, UUID 자리에 문자열이 저장된 채 응답으로 나간다.
    model_config = ConfigDict(validate_default=True, validate_assignment=True)

    # 센서 리포트 주기 30초 × 3. 허브(900초)보다 훨씬 짧은 것은 보고가 그만큼 잦기 때문이다.
    OFFLINE_THRESHOLD_SECONDS: ClassVar[int] = 90

    # 센서 보고 주기의 허용 범위 (최소, 최대) 초.
    # 아래는 노드·네트워크 과부하, 위는 제어에 쓸 만큼 신선하지 않은 선이다.
    # 이 범위는 DTO·`NodeConfigService` 와 짝이다(격자 §4) — 한쪽만 고치면 같은 위반이
    # 422 와 AppException 으로 갈린다.
    REPORT_INTERVAL_LIMITS: ClassVar[tuple[int, int]] = (5, 3600)

    id: UUID
    aircon_id: Optional[UUID] = None  # 아직 에어컨에 매핑 안 된 노드 허용 → Optional
    hub_id: Optional[UUID] = None  # 배치가 없으면(한 번도 안 붙었거나 떼어졌으면) None
    name: Optional[str] = None
    mac_address: str
    node_type: NodeType
    firmware_version: str
    install_location: Optional[str] = None
    install_note: Optional[str] = None
    setpoint_offset: float = 0.0  # 존(센서)별 목표온도 오프셋(℃). base setpoint 에 가산. 기본 0 = 무회귀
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
        고아가 된다(그 존재 확인은 조회가 필요해 도메인 서비스 몫).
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

    @classmethod
    def place(
        cls,
        *,
        hub_id: UUID,
        mac_address: str,
        node_type: NodeType | str,
        now: datetime,
    ) -> Node:
        """관리자가 허브 밑에 배치해서 태어난다. **수신 준비 중으로 시작한다.**

        `provision`(보고로 태어남, `ONLINE`)과 뜻이 갈려 팩토리를 따로 둔다 — 그쪽
        docstring 이 이미 적어 뒀듯 *"보고가 왔다는 것 자체가 살아 있다는 증거"* 인데,
        이 팩토리는 아직 그 증거(첫 보고)가 없다. 관리자가 화이트리스트에 올렸을 뿐 노드가
        스스로 말을 건 적은 없으므로 `ONLINE` 이라 적으면 거짓말이 된다.
        """
        return cls(
            id=uuid7(),
            hub_id=hub_id,
            mac_address=mac_address,
            node_type=NodeType(node_type),
            firmware_version="unknown",
            status=DeviceStatus.PROVISIONING,
            last_seen_at=None,
            created_at=now,
            updated_at=now,
        )

    # ── 질문 — 저장된 것과 보이는 것은 다르다 ────────────────────────────
    #
    # `effective_status`·`is_online` 은 `ReportingDevice` 가 진다(허브와 같은 판정).

    def is_type(self, node_type: NodeType | str) -> bool:
        """제 타입인가. 온도센서 슬롯에 제어노드를 붙이는 오배선을 막는 판정이다.

        문자열로 물어도 같게 답한다 — 저장소·DTO 가 아직 raw 문자열을 넘긴다.
        """
        return self.node_type == node_type

    def is_paired(self) -> bool:
        """어느 에어컨에든 물려 있나."""
        return self.aircon_id is not None

    def is_paired_with(self, aircon_id: UUID) -> bool:
        """이 에어컨에 물려 있나."""
        return self.aircon_id is not None and self.aircon_id == aircon_id

    def belongs_to_hub(self, hub_id: UUID) -> bool:
        """이 허브에 붙어 있나.

        명령은 허브를 거쳐 BLE 로 나간다 — 남의 허브에 붙은 노드 MAC 을 실어 보내면 그
        허브는 자기 주변에서 그것을 못 찾는데, **요청자는 200 과 `cmd_id` 를 받는다.**
        잘못 갔다는 것을 알 방법이 없어서, 보내기 전에 물어야 한다.
        """
        return self.hub_id == hub_id

    # ── 상태 변경 ─────────────────────────────────────────────────────────
    #
    # `mark_seen` 은 `ReportingDevice` 가 진다.

    def pair_with(self, aircon_id: UUID, *, now: datetime) -> None:
        """에어컨에 물린다.

        같은 에어컨으로의 재페어링은 **멱등 허용**이다 — 거부하면 재시도가 500 이 된다.

        여기서 지지 않는 것: 같은 매장인지(허브를 거쳐야 안다), 그 타입 슬롯이 이미
        찼는지(여러 행이라 DB 가 진다).

        Raises:
            AppException: 이미 **다른** 에어컨에 물려 있으면
                DeviceErrorCode.NODE_ALREADY_PAIRED.
        """
        if self.is_paired() and not self.is_paired_with(aircon_id):
            raise AppException(DeviceErrorCode.NODE_ALREADY_PAIRED)
        self.aircon_id = aircon_id
        self.updated_at = now

    def unpair(self, *, now: datetime) -> None:
        """에어컨에서 떼어낸다. **멱등이다**(`Hub.release_from_store` 와 같은 근거)."""
        self.aircon_id = None
        self.updated_at = now

    def place_on(self, hub_id: UUID, *, now: datetime) -> "Node":
        """이 허브 소속으로 정한 새 인스턴스를 낸다. 원본은 그대로다.

        저장소 원자가 멱등·이동을 이 반환값과 원본의 `id`·`hub_id` 비교로 가른다 —
        그래서 제자리 변경이 아니라 새 인스턴스를 낸다.
        """
        return self.model_copy(update={"hub_id": hub_id, "updated_at": now})

    def unplace(self, *, now: datetime) -> "Node":
        """배치를 뗀다 — 허브 소속과 에어컨 페어링을 함께 비운 새 인스턴스를 낸다."""
        return self.model_copy(update={"hub_id": None, "aircon_id": None, "updated_at": now})

    def change_type(self, node_type: NodeType | str, *, now: datetime) -> None:
        """용도를 바꾼다 — 같은 보드에 펌웨어만 다르게 구우면 센서 ↔ IR 전환이 실제로 일어난다.

        **전환하면 에어컨에서 반드시 떨어진다.** 슬롯 부분 UNIQUE
        `uq_nodes_active_aircon_type (aircon_id, node_type)` 이 **에어컨당 타입별 한 자리**다.
        SENSOR→IR 로 바꾸면 그 에어컨의 IR 자리에 **이미 다른 노드가 저장돼 있을 수 있어**
        충돌한다. 붙은 채로 타입만 갈면 그 위반이 저장 시점에 터지므로 여기서 끊는다 —
        페어링은 사람이 다시 한다.

        같은 타입으로의 전환은 **멱등 허용**이다(`pair_with` 와 같은 판단) — 아무것도 하지
        않고 통과한다. 재시도가 에러가 되지 않게, 그리고 멀쩡한 페어링을 끊지 않게.

        어휘는 `NodeType(node_type)` 으로 접는다(`provision` 과 같다) — 원시 문자열이
        그대로 SQL 까지 가면 `ck_nodes_node_type` 위반으로 터진다.

        NOTE 서버 전환은 대장을 맞추는 것뿐이다. 노드는 announce 에서 `node_type` 을
        자기신고하므로 펌웨어를 안 굽고 전환만 하면 다음 announce 가 되돌린다.

        Raises:
            ValueError: `NodeType` 에 없는 어휘면.
        """
        new_type = NodeType(node_type)
        if self.node_type is new_type:
            return
        self.node_type = new_type
        self.aircon_id = None
        self.updated_at = now

    # ── 값 규칙 — 인스턴스가 없어도 물을 수 있다 ─────────────────────────

    @classmethod
    def ensure_report_interval(cls, seconds: int) -> int:
        """센서 보고 주기가 허용 범위인지 확인하고 그대로 돌려준다.

        설정 명령을 만드는 쪽은 값만 들고 노드를 조회하지 않아 클래스 메서드다.

        Raises:
            AppException: 범위 밖이면 DeviceErrorCode.INTERVAL_OUT_OF_RANGE.
        """
        minimum, maximum = cls.REPORT_INTERVAL_LIMITS
        if not (minimum <= seconds <= maximum):
            raise AppException(DeviceErrorCode.INTERVAL_OUT_OF_RANGE)
        return seconds
