"""application 레이어의 유스케이스 집약 배럴(public API).

목적: auth·control·device·feedback·insights·member·membership·ops·store 서브모듈에 흩어진
      모든 *Usecase 클래스를 이 패키지 최상단 이름공간으로 끌어올려, driving 어댑터
      (HTTP 라우터 등)가 `from app.core.application import XUsecase` 한 줄로 조율자를 얻게 한다.
핵심책임: 재수출(re-export)과 __all__ 관리뿐. 비즈니스 규칙·I/O 없음.
주요 협력자: 하위 유스케이스 모듈들(이들이 실제로 domain·ports를 조율). 이 파일 자체는 그들을 묶기만 한다.
"""

from app.core.application.auth import (
    CurrentSession,
    DevAuthTokenUsecase,
    GetCurrentSessionUsecase,
    JoinStoreUsecase,
    LogoutUsecase,
    RefreshTokenUsecase,
    SocialLoginUsecase,
    VerifyDashboardAdminUsecase,
)
from app.core.application.control import (
    GetControlStatusUsecase,
    ManualControlUsecase,
)
from app.core.application.device import (
    CreateAirconUsecase,
    DeleteAirconUsecase,
    GetAirconDetailUsecase,
    GetCommandsLogsUsecase,
    GetHubDetailUsecase,
    GetSensorReadingLogsUsecase,
    HubStatusUsecase,
    ListAirconsWithNodesUsecase,
    ListHubsUsecase,
    ListUnassignedNodesUsecase,
    ListUnregisteredHubsUsecase,
    PairNodesWithAirconUsecase,
    RegisterHubUsecase,
    TestUsecase,
    UnpairNodeFromAirconUsecase,
    UnregisterHubUsecase,
    UpdateAirconUsecase,
)
from app.core.application.feedback import (
    CreateMobileFeedbackUsecase,
)
from app.core.application.insights import (
    GetMobileRecentEventsUsecase,
    GetSavingsEstimateUsecase,
)
from app.core.application.member import (
    CreateUserUsecase,
    GetUserUsecase,
    ListUsersUsecase,
    SuspendUserUsecase,
    UpdateUserUsecase,
)
from app.core.application.membership import (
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
    GetStoreStatusSnapshotUsecase,
    GetStoreSettingsUsecase,
    GetStoreDetailUsecase,
    GetStoreScheduleUsecase,
    ListStoresUsecase,
    SaveStoreScheduleUsecase,
    UpdateStoreBusinessHoursUsecase,
    UpdateStoreTemperatureRangeUsecase,
)

# __all__: `from app.core.application import *` 시 노출 이름을 명시 고정 —
# 배럴의 공개 계약이자, 어떤 유스케이스가 애플리케이션 정면 API인지의 단일 소스.
__all__ = [
    "CreateMobileFeedbackUsecase",
    "ArchiveMembershipUsecase",
    "CreateAirconUsecase",
    "CreateMembershipUsecase",
    "CreateUserUsecase",
    "CreateStoreInvitationUsecase",
    "CancelWorkOrderUsecase",
    "CompleteWorkOrderUsecase",
    "CreateStoreUsecase",
    "CreateWorkOrderUsecase",
    "CurrentSession",
    "DeleteAirconUsecase",
    "DevAuthTokenUsecase",
    "GetAirconDetailUsecase",
    "GetCommandsLogsUsecase",
    "GetControlStatusUsecase",
    "GetCurrentSessionUsecase",
    "GetUserUsecase",
    "GetHubDetailUsecase",
    "GetSavingsEstimateUsecase",
    "GetSensorReadingLogsUsecase",
    "GetStoreDetailUsecase",
    "GetStoreScheduleUsecase",
    "GetWorkOrderDetailUsecase",
    "ListAirconsWithNodesUsecase",
    "ListMembershipsUsecase",
    "ListUsersUsecase",
    "ListHubsUsecase",
    "ListStoresUsecase",
    "ListUnassignedNodesUsecase",
    "ListUnregisteredHubsUsecase",
    "ListWorkOrdersUsecase",
    "GetStoreStatusSnapshotUsecase",
    "GetMobileRecentEventsUsecase",
    "GetStoreSettingsUsecase",
    "HubStatusUsecase",
    "JoinStoreUsecase",
    "LogoutUsecase",
    "ManualControlUsecase",
    "PairNodesWithAirconUsecase",
    "RefreshTokenUsecase",
    "RegisterHubUsecase",
    "RevokeStoreInvitationUsecase",
    "SaveStoreScheduleUsecase",
    "SocialLoginUsecase",
    "SuspendUserUsecase",
    "TransferStoreOwnerUsecase",
    "TestUsecase",
    "UnpairNodeFromAirconUsecase",
    "UnregisterHubUsecase",
    "UpdateAirconUsecase",
    "UpdateMembershipUsecase",
    "UpdateUserUsecase",
    "UpdateStoreBusinessHoursUsecase",
    "UpdateStoreTemperatureRangeUsecase",
    "VerifyDashboardAdminUsecase",
]
