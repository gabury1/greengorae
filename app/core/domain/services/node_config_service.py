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
        return Command(target=hub_id, type="HUB_RESET")
