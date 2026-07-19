#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case (패키지 집약/배럴)   [폴더: application/device]
# 왜 이 레이어인가: 이 파일은 device 유스케이스 클래스들을 한곳에 re-export 하는
#   패키지 진입점(barrel)이다. 자체 로직·조율은 없고, application 레이어에 속한
#   유스케이스들의 공개 표면(public surface)을 모아 상위(어댑터 등)가 짧은 경로로
#   import 하게 해준다. 모아지는 대상이 전부 유스케이스이므로 소속도 Application이다.
# 의존 규칙: application → ports·domain 방향만 허용. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import 대상이 전부 app.core.application.device.* (같은 application 레이어 내부)
#   뿐이라 바깥으로 새는 참조 없음. 어댑터/인프라/프레임워크 import 0.
#═══════════════════════════════════════════════════════
"""device 유스케이스 패키지의 공개 진입점(barrel/집약 모듈).

목적: application/device 하위에 파일별로 흩어진 유스케이스 클래스들을 한 네임스페이스로
  묶어, 소비 측(주로 inbound 어댑터의 라우터/DI 배선)이 개별 모듈 경로 대신
  `from app.core.application.device import XxxUsecase` 한 줄로 쓰게 한다.
핵심 책임: 재수출(re-export)과 __all__ 노출 관리뿐. 비즈니스 규칙·조율·I/O는 없음.
주요 협력자: 여기서 모으는 각 *_usecase 모듈(에어컨 CRUD/페어링, 허브 등록·상태,
  노드 리셋, 프로토콜·인터벌 설정, 센서/커맨드 로그 조회 등)이 실제 조율 주체다.
"""
from app.core.application.device.set_protocol_usecase import SetProtocolUsecase
from app.core.application.device.set_interval_usecase import SetIntervalUsecase
from app.core.application.device.reset_node_usecase import ResetNodeUsecase
from app.core.application.device.reset_hub_usecase import ResetHubUsecase
from app.core.application.device.create_aircon_usecase import CreateAirconUsecase
from app.core.application.device.update_aircon_usecase import UpdateAirconUsecase
from app.core.application.device.delete_aircon_usecase import DeleteAirconUsecase
from app.core.application.device.get_aircon_detail_usecase import GetAirconDetailUsecase
from app.core.application.device.list_aircons_with_nodes_usecase import ListAirconsWithNodesUsecase
from app.core.application.device.pair_nodes_with_aircon_usecase import PairNodesWithAirconUsecase
from app.core.application.device.unpair_node_from_aircon_usecase import UnpairNodeFromAirconUsecase
from app.core.application.device.list_hubs_usecase import ListHubsUsecase
from app.core.application.device.register_hub_usecase import RegisterHubUsecase
from app.core.application.device.get_hub_detail_usecase import GetHubDetailUsecase
from app.core.application.device.unregister_hub_usecase import UnregisterHubUsecase
from app.core.application.device.list_unassigned_nodes_usecase import ListUnassignedNodesUsecase
from app.core.application.device.list_unregistered_hubs_usecase import ListUnregisteredHubsUsecase
from app.core.application.device.get_sensor_reading_logs_usecase import GetSensorReadingLogsUsecase
from app.core.application.device.get_commands_logs_usecase import GetCommandsLogsUsecase
from app.core.application.device.hub_status_usecase import HubStatusUsecase
from app.core.application.device.test_usecase import TestUsecase

# __all__: 배럴의 공개 계약. `from ... import *` 및 도구의 심볼 인식 범위를 명시 고정한다.
__all__ = [
    "SetProtocolUsecase",
    "SetIntervalUsecase",
    "ResetNodeUsecase",
    "ResetHubUsecase",
    "CreateAirconUsecase",
    "UpdateAirconUsecase",
    "DeleteAirconUsecase",
    "GetAirconDetailUsecase",
    "ListAirconsWithNodesUsecase",
    "PairNodesWithAirconUsecase",
    "UnpairNodeFromAirconUsecase",
    "ListHubsUsecase",
    "RegisterHubUsecase",
    "GetHubDetailUsecase",
    "UnregisterHubUsecase",
    "ListUnassignedNodesUsecase",
    "ListUnregisteredHubsUsecase",
    "GetSensorReadingLogsUsecase",
    "GetCommandsLogsUsecase",
    "HubStatusUsecase",
    "TestUsecase",
]
