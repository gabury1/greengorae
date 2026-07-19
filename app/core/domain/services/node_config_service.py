#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Service   [폴더: domain/services]
# 왜 이 레이어인가: 노드/허브 설정 커맨드를 '만드는' 순수 규칙 덩어리다.
#   프로토콜이 지원 목록에 있는지, interval이 5~3600초 범위인지 같은 판정을
#   부작용 없이 수행하고 Command 값객체를 반환할 뿐 — I/O도, 전송도 하지 않는다.
#   지원 프로토콜↔decode_type 매핑, interval 경계값이 곧 이 도메인의 사업 규칙.
# 의존 규칙: domain은 안쪽 끝 — application/adapters/프레임워크를 절대 import 안 함.
#   (common 크로스커팅과 순수 값객체만 허용)
# 경계 점검: ✅ import는 app.common.error(에러 계약·크로스커팅)와
#   app.core.ports.models.device.Command(순수 데이터 값객체) 둘뿐. FastAPI·MQTT·DB·
#   어댑터 참조 0, I/O 0. Command가 ports/models 아래 있으나 인프라가 아닌 DTO라
#   의존 역전 위반 아님(허브로 실제 발행하는 건 바깥 어댑터의 몫).
#═══════════════════════════════════════════════════════
"""노드/허브 설정 커맨드 빌더 (순수 도메인 서비스).

목적: 에어컨 IR 노드·허브의 설정 변경 요청을 검증하고, 전송 가능한
      Command 값객체로 조립한다. 실제 발행/전송은 하지 않는다.
핵심 책임:
  - build_set_protocol: 프로토콜 이름을 허브 펌웨어가 소비하는 decode_type 숫자로 변환 (미지원 시 거부)
  - build_set_interval: 센서 보고 주기의 허용 범위 판정
  - build_reset / build_hub_reset: 초기화 커맨드 조립
주요 협력자:
  - app.core.ports.models.device.Command (반환 값객체)
  - app.common.error.AppException / DeviceErrorCode (규칙 위반 시그널)
"""
from app.common.error import AppException, DeviceErrorCode
from app.core.ports.models.device import Command

# 프로토콜 이름 → IRremoteESP8266 decode_type_t 값.
# 허브 펌웨어 handleSetProtocol은 payload의 "decode_type" 숫자를 소비한다.
SUPPORTED_PROTOCOLS: dict[str, int] = {
    "TCL112AC": 57,
    "SAMSUNG_AC": 46,
    "LG": 10,
    "LG2": 51,
    "DAIKIN": 16,
    "COOLIX": 15,
    "HAIER_AC": 38,
    "MITSUBISHI_AC": 20,
    "GREE": 24,
}


class NodeConfigService:
    def build_set_protocol(self, mac_address: str, protocol: str) -> Command:
        # 지원 목록 밖이면 커맨드를 만들지 않고 거부 — 허브가 모르는 decode_type을
        # 받아 오작동하는 걸 도메인 경계에서 차단.
        if protocol not in SUPPORTED_PROTOCOLS:
            raise AppException(DeviceErrorCode.UNSUPPORTED_PROTOCOL)
        return Command(
            target=mac_address,
            type="SET_PROTOCOL",
            payload={
                # 이름은 로깅/추적용, decode_type이 허브가 실제 소비하는 값
                "protocol": protocol,
                "decode_type": SUPPORTED_PROTOCOLS[protocol],
            },
        )

    def build_set_interval(self, mac_address: str, interval_sec: int) -> Command:
        # 5초 미만이면 노드/네트워크 과부하, 3600초(1시간) 초과면 제어가 무의미할 만큼
        # 센서 신선도가 떨어짐 — 둘 다 하드 범위로 막는다.
        if not (5 <= interval_sec <= 3600):
            raise AppException(DeviceErrorCode.INTERVAL_OUT_OF_RANGE)
        return Command(
            target=mac_address,
            type="SET_INTERVAL",
            payload={"interval_sec": interval_sec},
        )

    def build_reset(self, mac_address: str) -> Command:
        return Command(target=mac_address, type="RESET")

    def build_hub_reset(self, hub_id: str) -> Command:
        # target이 개별 노드 mac이 아니라 hub_id — 허브 자체 리셋이라 주소 단위가 다름.
        return Command(target=hub_id, type="HUB_RESET")
