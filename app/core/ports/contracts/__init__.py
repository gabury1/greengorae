"""ports · Contract — 포트가 주고받는 데이터 배럴.

포트 인터페이스에 딸린 입출력 타입이 산다. 도메인 개념(Entity·Vo)이 아니라
경계 계약이므로 domain/models 가 아니라 여기가 자리다.

접미사는 자율이다 — 조회 투영은 `*View`, 토큰이 주장하는 내용은 `*Claims`,
발행 봉투는 `*Envelope` 처럼 그 타입이 무엇인지를 각자 드러낸다.
"""

from app.core.ports.contracts.composite import (
    AirconWithNodesView,
    HubWithNodesView,
)
from app.core.ports.contracts.dashboard import (
    AirconView,
    DeviceSummaryView,
    HubView,
    MetricView,
    NodeView,
    PolicySummaryView,
    StoreDetailView,
    StoreOwnerView,
    StoreSummaryView,
)
from app.core.ports.contracts.device import (
    DeviceInventoryPageView,
    DeviceInventoryView,
)
from app.core.ports.contracts.insights import (
    SavingsCandidateView,
    SavingsEstimateInputsView,
)
from app.core.ports.contracts.telemetry import SensorReadingLogView
from app.core.ports.contracts.store import (
    RecentEventSourceView,
    StoreSettingsView,
    StoreStatusSnapshotView,
    StoreAirconSnapshotView,
)
from app.core.ports.contracts.work_order import (
    WorkOrderDetailView,
    WorkOrderDeviceView,
    WorkOrderSummaryView,
    WorkOrderView,
)

__all__ = [
    "AirconView",
    "AirconWithNodesView",
    "DeviceInventoryPageView",
    "DeviceInventoryView",
    "DeviceSummaryView",
    "HubView",
    "HubWithNodesView",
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
    "StoreAirconSnapshotView",
    "WorkOrderDetailView",
    "WorkOrderDeviceView",
    "WorkOrderSummaryView",
    "WorkOrderView",
]
