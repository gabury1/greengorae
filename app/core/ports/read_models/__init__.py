"""ports/read_models — 포트가 반환하는 조회 전용 read model 모음.

read model = 테이블 부분집합·조인·집계 투영(도메인 불변식 없음). **규칙: 전부 `*View` 접미사**
— 이름만 봐도 "조회 전용 read model"임이 드러난다(`*View`가 없으면 read model이 아니다).
쓰기용 도메인 모델(값객체·엔티티)은 domain/models에, ORM 엔티티는 adapters/…/orm에 있다.

레이어: ports 계층이라 domain.services·application·adapters가 위→아래로 참조하고,
read model 자신은 domain.models(엔티티·값객체)를 아래로 참조한다(둘 다 계약 허용).
"""

from app.core.ports.read_models.composite import (
    AirconWithNodesView,
    HubWithNodesView,
)
from app.core.ports.read_models.dashboard import (
    AirconView,
    CommandLogView,
    DeviceSummaryView,
    HubView,
    ManualControlRecordsView,
    ManualControlTargetView,
    MetricView,
    NodeView,
    PolicySummaryView,
    SavingsCandidateView,
    SavingsEstimateInputsView,
    SensorReadingLogView,
    StoreDetailView,
    StoreOwnerView,
    StoreSummaryView,
)
from app.core.ports.read_models.store import (
    RecentEventSourceView,
    StoreSettingsView,
    StoreStatusSnapshotView,
    StoreZoneSnapshotView,
)
from app.core.ports.read_models.work_order import (
    WorkOrderCloseResultView,
    WorkOrderDetailView,
    WorkOrderDeviceView,
    WorkOrderSummaryView,
    WorkOrderView,
)

__all__ = [
    "AirconView",
    "AirconWithNodesView",
    "CommandLogView",
    "DeviceSummaryView",
    "HubView",
    "HubWithNodesView",
    "ManualControlRecordsView",
    "ManualControlTargetView",
    "MetricView",
    "NodeView",
    "PolicySummaryView",
    "RecentEventSourceView",
    "SavingsCandidateView",
    "SavingsEstimateInputsView",
    "SensorReadingLogView",
    "StoreDetailView",
    "StoreOwnerView",
    "StoreSettingsView",
    "StoreStatusSnapshotView",
    "StoreSummaryView",
    "StoreZoneSnapshotView",
    "WorkOrderCloseResultView",
    "WorkOrderDetailView",
    "WorkOrderDeviceView",
    "WorkOrderSummaryView",
    "WorkOrderView",
]
