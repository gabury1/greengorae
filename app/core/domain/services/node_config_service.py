from app.common.error import AppException, DeviceErrorCode
from app.core.ports.models.device import Command

SUPPORTED_PROTOCOLS = [
    "TCL112AC",
    "SAMSUNG_AC",
    "LG",
    "DAIKIN",
    "COOLIX",
    "HAIER_AC",
    "MITSUBISHI_AC",
    "GREE",
]


class NodeConfigService:
    def build_set_protocol(self, mac_address: str, protocol: str) -> Command:
        if protocol not in SUPPORTED_PROTOCOLS:
            raise AppException(DeviceErrorCode.UNSUPPORTED_PROTOCOL)
        return Command(
            target=mac_address,
            type="SET_PROTOCOL",
            payload={"protocol": protocol},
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
