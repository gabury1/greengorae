# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: domain/services]
# 왜 이 레이어인가: 이 파일은 순수 규칙 판정이 아니라, 주입받은 DeviceRepository '포트'를 통해
#   허브/노드를 조회·upsert 하는 영속화 부작용을 조율한다. 즉 driving 입력(허브/노드 등록)을
#   받아 도메인 모델(Hub/Node)과 포트를 엮어 '기기 등록'이라는 유스케이스를 완성한다.
#   자체 비즈니스 규칙은 "허브 없으면 등록 거부" 정도로 얕고, 본질은 포트 경유 조율이라 도메인
#   서비스(부작용 0)가 아니라 애플리케이션 유스케이스로 판정한다(폴더는 domain/services지만).
# 의존 규칙: application은 ports·domain·common(크로스커팅)만 import. 어댑터/FastAPI/SQLAlchemy 등
#   구체 인프라 직접 import 금지, I/O는 반드시 포트(DeviceRepository) 경유.
# 경계 점검: ✅ import는 app.common.error(크로스커팅)·domain.models.device·ports.device_repository뿐.
#   영속화는 self.repo(포트) 인터페이스로만 하고 구체 리포지토리 구현을 직접 참조하지 않는다 →
#   의존 화살표(바깥→안, 구현은 주입) 준수. (폴더 위치와 실제 역할의 불일치만 구조적 참고사항)
# ═══════════════════════════════════════════════════════
"""기기(허브/노드) 등록 유스케이스.

목적: 디바이스가 최초 접속하거나 재보고할 때 허브와 그 하위 노드를 존재 보장(upsert)한다.
핵심 책임:
  - upsert_hub: MAC만으로 허브 레코드를 멱등 생성/갱신(펌웨어 미상은 "unknown" 기본값).
  - upsert_node: 상위 허브 존재를 먼저 검증한 뒤 노드를 upsert. 고아 노드 생성 방지.
주요 협력자:
  - DeviceRepository(포트): 실제 저장/조회는 이 포트 구현(아웃바운드 어댑터)에 위임.
  - Hub/Node(도메인 모델): 반환 타입이자 개념 핵.
  - AppException/DeviceErrorCode(크로스커팅): 허브 부재 등 도메인 오류 신호.
"""

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device import DeviceStatus, Hub, Node
from app.core.ports.device_repository import DeviceRepository


class DeviceRegistrationService:
    def __init__(self, repo: DeviceRepository):
        self.repo = repo

    def upsert_hub(self, mac_address: str) -> Hub:
        # 최초 접속 시 이름/펌웨어를 알 수 없으므로 MAC을 이름 자리표시자로, 펌웨어는 "unknown"으로.
        # 이후 실제 보고가 오면 갱신되는 것을 전제로 한 멱등 upsert.
        # 상태 전이 결정은 도메인 몫: heartbeat 수신 = ONLINE 복귀(저장소는 이 값을 반영만).
        return self.repo.upsert_hub(
            mac_address, name=mac_address, firmware_version="unknown", status=DeviceStatus.ONLINE
        )

    def upsert_node(self, hub_mac: str, node_mac: str, node_type: str) -> Node:
        hub = self.repo.find_hub_by_mac(hub_mac)
        # WHY: 상위 허브가 없는 노드는 소속이 없는 고아가 되므로 등록 자체를 거부한다.
        if hub is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # 센서 리포트 수신 = ONLINE 전이(도메인 결정, 저장소 반영만).
        return self.repo.upsert_node(
            hub.id, node_mac, node_type, firmware_version="unknown", status=DeviceStatus.ONLINE
        )
