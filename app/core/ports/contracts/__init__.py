"""ports · Contract — 포트가 주고받는 데이터 배럴."""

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
