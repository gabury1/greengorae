"""application 레이어의 유스케이스 집약 배럴(public API).

목적: auth·control·device·feedback·insights·member·membership·ops·store·zone 서브모듈에 흩어진
      *Usecase 클래스를 이 패키지 최상단 이름공간으로 끌어올려, driving 어댑터
      (HTTP 라우터 등)가 `from app.core.application import XUsecase` 한 줄로 조율자를 얻게 한다.
      **전부는 아니다** — device 명령·리셋 갈래 넷(`SetIntervalUsecase`·`SetProtocolUsecase`·
      `ResetHubUsecase`·`ResetNodeUsecase`)은 여기 안 올라와 있고, `device_router` 가
      `from app.core.application.device import (…)` 로 하위 배럴에서 직접 받는다. 그만큼
      "정면 API 의 단일 소스" 가 아직 안 닫혔다.
핵심책임: 재수출(re-export)과 __all__ 관리뿐. 비즈니스 규칙·I/O 없음.
주요 협력자: 하위 유스케이스 모듈들(이들이 실제로 domain·ports를 조율). 이 파일 자체는 그들을 묶기만 한다.
"""

from app.core.application.auth import (
    MobileSession,
    DevAuthTokenUsecase,
    ResolveMobileSessionUsecase,
    LogoutUsecase,
    RefreshTokenUsecase,
    SocialLoginUsecase,
    ResolveDashboardSessionUsecase,
)
from app.core.application.control import (
    DispatchZoneScheduleUsecase,
    GetControlStatusUsecase,
    ManualControlUsecase,
)
from app.core.application.device import (
    AssignHubUsecase,
    CreateAirconUsecase,
    ListDevicesUsecase,
    RegisterDeviceUsecase,
    UpdateDeviceUsecase,
    DeleteDeviceUsecase,
    RetireDeviceUsecase,
    RestoreDeviceUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetCommandsLogsUsecase,
    GetHubDetailUsecase,
    GetSensorReadingLogsUsecase,
    HubStatusUsecase,
    ListAirconsWithNodesUsecase,
    ListHubsUsecase,
    ListUnassignedHubsUsecase,
    ListUnassignedNodesUsecase,
    PairNodesWithAirconUsecase,
    TestUsecase,
    UnassignHubUsecase,
    UnpairNodeFromAirconUsecase,
    UpdateAirconUsecase,
)
from app.core.application.feedback import (
    CreateFeedbackUsecase,
)
from app.core.application.insights import (
    GetRecentEventsUsecase,
    ListZoneScheduleChangesUsecase,
)
from app.core.application.member import (
    GetMemberUsecase,
    ListMembersUsecase,
    SuspendMemberUsecase,
    UpdateMemberUsecase,
)
from app.core.application.membership import (
    JoinStoreUsecase,
    ArchiveMembershipUsecase,
    CreateMembershipUsecase,
    CreateStoreInvitationUsecase,
    ListMembershipsUsecase,
    RevokeStoreInvitationUsecase,
    TransferStoreOwnerUsecase,
    UpdateMembershipUsecase,
)
from app.core.application.ops import (
    CancelWorkOrderUsecase,
    CompleteWorkOrderUsecase,
    CreateWorkOrderUsecase,
    GetWorkOrderDetailUsecase,
    ListWorkOrdersUsecase,
)
from app.core.application.store import (
    CreateStoreUsecase,
    GetMobileHomeUsecase,
    GetStoreSettingsUsecase,
    GetStoreDetailUsecase,
    GetStoreScheduleUsecase,
    ListStoresUsecase,
    SaveStoreScheduleUsecase,
    UpdateStoreBusinessHoursUsecase,
    UpdateStoreTemperatureRangeUsecase,
)
from app.core.application.zone import (
    AssignAirconToZoneUsecase,
    CreateZoneUsecase,
    DeleteZoneUsecase,
    DetachAirconFromZoneUsecase,
    ExpandFeedbackUsecase,
    GetZoneDetailUsecase,
    GetZoneReadingsUsecase,
    GetZoneScheduleUsecase,
    GetZoneSetpointHistoryUsecase,
    ListZonesUsecase,
    SaveZoneScheduleUsecase,
    SetZoneOperationModeUsecase,
    UpdateZoneUsecase,
)

# __all__: `from app.core.application import *` 시 노출 이름을 명시 고정 —
# 배럴의 공개 계약이자, 어떤 유스케이스가 애플리케이션 정면 API인지의 단일 소스.
__all__ = [
    "CreateFeedbackUsecase",
    "ArchiveMembershipUsecase",
    "AssignHubUsecase",
    "CreateAirconUsecase",
    "CreateMembershipUsecase",
    "CreateStoreInvitationUsecase",
    "CancelWorkOrderUsecase",
    "CompleteWorkOrderUsecase",
    "CreateStoreUsecase",
    "CreateWorkOrderUsecase",
    "MobileSession",
    "DeleteAirconUsecase",
    "DevAuthTokenUsecase",
    "GetAirconDetailUsecase",
    "GetCommandsLogsUsecase",
    "GetControlStatusUsecase",
    "ResolveMobileSessionUsecase",
    "GetMemberUsecase",
    "GetHubDetailUsecase",
    "GetSensorReadingLogsUsecase",
    "GetStoreDetailUsecase",
    "GetStoreScheduleUsecase",
    "GetWorkOrderDetailUsecase",
    "ListAirconsWithNodesUsecase",
    "ListDevicesUsecase",
    "ListMembershipsUsecase",
    "ListMembersUsecase",
    "ListHubsUsecase",
    "ListStoresUsecase",
    "ListUnassignedHubsUsecase",
    "ListUnassignedNodesUsecase",
    "ListWorkOrdersUsecase",
    "GetMobileHomeUsecase",
    "GetRecentEventsUsecase",
    "ListZoneScheduleChangesUsecase",
    "GetStoreSettingsUsecase",
    "HubStatusUsecase",
    "JoinStoreUsecase",
    "LogoutUsecase",
    "DispatchZoneScheduleUsecase",
    "ManualControlUsecase",
    "PairNodesWithAirconUsecase",
    "RefreshTokenUsecase",
    "RegisterDeviceUsecase",
    "UpdateDeviceUsecase",
    "DeleteDeviceUsecase",
    "RetireDeviceUsecase",
    "RestoreDeviceUsecase",
    "RevokeStoreInvitationUsecase",
    "SaveStoreScheduleUsecase",
    "SocialLoginUsecase",
    "SuspendMemberUsecase",
    "TransferStoreOwnerUsecase",
    "TestUsecase",
    "UnassignHubUsecase",
    "UnpairNodeFromAirconUsecase",
    "UpdateAirconUsecase",
    "UpdateMembershipUsecase",
    "UpdateMemberUsecase",
    "UpdateStoreBusinessHoursUsecase",
    "UpdateStoreTemperatureRangeUsecase",
    "ResolveDashboardSessionUsecase",
    "AssignAirconToZoneUsecase",
    "CreateZoneUsecase",
    "DeleteZoneUsecase",
    "DetachAirconFromZoneUsecase",
    "ExpandFeedbackUsecase",
    "GetZoneDetailUsecase",
    "GetZoneReadingsUsecase",
    "GetZoneScheduleUsecase",
    "GetZoneSetpointHistoryUsecase",
    "ListZonesUsecase",
    "SaveZoneScheduleUsecase",
    "SetZoneOperationModeUsecase",
    "UpdateZoneUsecase",
]
