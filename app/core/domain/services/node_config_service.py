from app.core.ports.models.device import Command


class NodeConfigService:
    def build_set_protocol(self, mac_address: str, protocol: str) -> Command:
        raise NotImplementedError

    def build_set_interval(self, mac_address: str, interval_sec: int) -> Command:
        raise NotImplementedError

    def build_reset(self, mac_address: str) -> Command:
        raise NotImplementedError

    def build_hub_reset(self, hub_id: str) -> Command:
        raise NotImplementedError
