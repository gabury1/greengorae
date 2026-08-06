"""application · Result — 설치 작업서 한 건의 **상세**가 채널로 나가는 모양.

돌려주는 usecase 는 셋이다: 생성(`CreateWorkOrderUsecase`) · 상세 조회
(`GetWorkOrderDetailUsecase`) · 종료(완료·취소가 `WorkOrderCloseResult.work_order` 칸에
실어 낸다). 셋이 나눠 가지므로 어느 한 usecase 파일 안이 아니라 이 폴더가 자리다.

값은 조회 투영(`ports.contracts.work_order` 의 `WorkOrderDetailView` ·
`WorkOrderDeviceView`)에서 **골라** 옮긴다 — 통째로 품지 않는다. 옮겨 담는 자리는
아래 `of` 둘뿐이라, 필드가 늘어도 고칠 곳은 그 자리다.

- 상태·종류는 문자열이 아니라 도메인 어휘로 든다. 투영은 DB 컬럼을 그대로 실어 `str`
  이지만 값 자체는 DB CHECK 가 어휘와 1:1 로 묶고 있다(`ck_work_orders_status` ·
  `ck_nodes_node_type` · `ck_hubs_status`/`ck_nodes_status`). 셋 다 StrEnum 이라
  직렬화 모양은 문자열 그대로다.
- NOTE 필드 이름뿐 아니라 **선언 순서**도 계약이다. 라우터가 `success()` 로 통과시키고
  wire 스냅샷 넷이 그 바이트를 그대로 박제한다(`dashboard_create_work_order` ·
  `dashboard_get_work_order_detail` · `dashboard_complete_work_order` ·
  `dashboard_cancel_work_order`) — 순서를 바꾸면 그 넷이 깨진다.
"""

from datetime import date, datetime
from typing import Literal, Optional
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.enums.node_type import NodeType
from app.core.domain.models.ops.enums.work_order_status import WorkOrderStatus
from app.core.ports.contracts.work_order import WorkOrderDetailView, WorkOrderDeviceView


class WorkOrderDeviceResult(BaseModel):
    """작업서에 배정된 장치 한 대 — 상세가 목록으로 품는 중첩 Result.

    허브 XOR 노드다. 배정 시점 스냅샷(`mac_address`·`name`)과 조회 시점 라이브 조인
    (`node_type`·`device_status`)이 한 모양에 섞여 있어, 원본 장치가 지워지면 앞은
    남고 뒤만 빈다 — "이력은 남고 현재 상태만 없는" 표현이 그래서 성립한다.
    """

    # 응답 본문의 일부다 — 라우터가 이 모양을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    id: UUID  # 배정 행(`work_order_devices`)의 uuid7. 장치 자체의 id 가 아니다
    hub_id: Optional[UUID]  # `device_kind` 가 "HUB" 일 때만 채워진다. 원본 허브가 삭제되면 None(FK SET NULL)
    node_id: Optional[UUID]  # `device_kind` 가 "NODE" 일 때만. 원본 노드가 삭제되면 None(FK SET NULL)
    device_kind: Literal["HUB", "NODE"]  # 위 두 칸 중 어느 쪽이 채워지는지를 가른다
    mac_address: str  # 배정 시점 스냅샷. 원본 장치가 삭제·재배정돼도 이 값은 안 바뀐다
    name: Optional[str]  # 배정 시점 스냅샷 이름. 이름 없이 배정된 장치면 None
    # 아래 둘은 라이브 조인이라 원본 장치가 삭제됐으면 빈다.
    node_type: Optional[NodeType]  # SENSOR_NODE | IR_NODE. 허브면 None
    device_status: Optional[DeviceStatus]  # ONLINE | OFFLINE | PROVISIONING

    @classmethod
    def of(cls, view: WorkOrderDeviceView) -> "WorkOrderDeviceResult":
        """조회 투영에서 옮긴다 — 투영이 문자열로 실어 온 종류·상태가 여기서 어휘로 좁혀진다."""
        return cls(
            id=view.id,
            hub_id=view.hub_id,
            node_id=view.node_id,
            device_kind=view.device_kind,
            mac_address=view.mac_address,
            name=view.name,
            node_type=view.node_type,
            device_status=view.device_status,
        )


class WorkOrderDetailResult(BaseModel):
    """설치 작업서 한 건의 상세 — 배정 장치를 낱개로 편다.

    이름의 `Detail` 은 짝이 되는 `WorkOrderSummaryResult`(목록 한 줄)와 가르는 말이다 —
    저쪽은 장치를 수(`device_count`)로만 답하고, 이쪽은 장치를 목록으로 답한다.
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    id: UUID  # 작업서 uuid7
    store_id: UUID  # 설치 대상 매장
    installer_name: str  # 설치 기사 이름. 공백만일 수 없고 100자 이하(엔티티가 trim·상한을 건다)
    installer_phone: Optional[str]  # 설치 기사 연락처, 32자 이하. 안 받았으면 None
    scheduled_date: date  # 방문 예정일(YYYY-MM-DD). 시각은 담지 않는다
    status: WorkOrderStatus  # SCHEDULED | COMPLETED | CANCELED
    note: Optional[str]  # 설치 메모, 500자 이하. 없으면 None
    completed_at: Optional[datetime]  # 완료 처리 시각(UTC). COMPLETED 가 아니면 None
    canceled_at: Optional[datetime]  # 취소 처리 시각(UTC). CANCELED 가 아니면 None
    # 생성 시각(UTC, DB 시계)이자 목록 정렬 키. 비는 경로는 실제로 없고, 투영이 Optional 이라 모양만 따라간다.
    created_at: Optional[datetime]
    store_name: str  # `store_id` 매장의 표시 이름 — 조인으로 얻는다. 매장 조인이 끊기면 상세 자체가 안 나온다
    devices: list[WorkOrderDeviceResult]  # 배정 장치 전량. 허브 먼저, 그 안은 배정 순. 없으면 빈 리스트

    @classmethod
    def of(cls, view: WorkOrderDetailView) -> "WorkOrderDetailResult":
        """조회 투영에서 옮긴다 — 필요한 필드만 골라서.

        투영이 문자열로 싣고 온 상태가 여기서 도메인 어휘로 좁혀진다(선언된 필드 타입으로
        pydantic 이 검증하며 변환한다). 값이 어휘 밖일 수 없는 근거는 DB CHECK 다.

        Args:
            view: 조회 포트(`WorkOrderQueries.get_work_order_detail`)나 정본 저장소
                (`WorkOrderRepository.schedule`)가 돌려준 상세 투영. `None` 을 받지
                않는다 — "없음"을 어느 에러로 올릴지는 부르는 usecase 가 정한다.
        Returns:
            같은 작업서의 채널 밖 모양. 배정 장치가 없으면 `devices` 는 빈 리스트다.
        """
        return cls(
            id=view.id,
            store_id=view.store_id,
            installer_name=view.installer_name,
            installer_phone=view.installer_phone,
            scheduled_date=view.scheduled_date,
            status=view.status,
            note=view.note,
            completed_at=view.completed_at,
            canceled_at=view.canceled_at,
            created_at=view.created_at,
            store_name=view.store_name,
            devices=[WorkOrderDeviceResult.of(device) for device in view.devices],
        )
