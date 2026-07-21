import pytest

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.services.device.node_config_service import NodeConfigService


class TestNodeConfigService:
    def test_build_set_protocol_success(self, node_config_service: NodeConfigService):
        """지원되는 프로토콜로 SET_PROTOCOL 명령을 빌드하면 Command가 반환된다."""
        result = node_config_service.build_set_protocol("AA:BB:CC:DD:EE:01", "TCL112AC")

        assert result.type == "SET_PROTOCOL"
        assert result.target == "AA:BB:CC:DD:EE:01"
        assert "protocol" in result.payload
        assert result.payload["protocol"] == "TCL112AC"
        assert result.payload["decode_type"] == 57

    @pytest.mark.parametrize(
        "protocol, decode_type",
        [
            ("TCL112AC", 57),
            ("SAMSUNG_AC", 46),
            ("LG", 10),
            ("LG2", 51),
            ("DAIKIN", 16),
            ("COOLIX", 15),
            ("HAIER_AC", 38),
            ("MITSUBISHI_AC", 20),
            ("GREE", 24),
        ],
    )
    def test_build_set_protocol_decode_type(
        self,
        node_config_service: NodeConfigService,
        protocol: str,
        decode_type: int,
    ):
        """payload에 허브 펌웨어가 소비하는 IRremoteESP8266 decode_type 숫자가 포함된다."""
        result = node_config_service.build_set_protocol("AA:BB:CC:DD:EE:01", protocol)

        assert result.payload["protocol"] == protocol
        assert result.payload["decode_type"] == decode_type
        assert isinstance(result.payload["decode_type"], int)

    def test_build_set_protocol_unsupported(self, node_config_service: NodeConfigService):
        """지원되지 않는 프로토콜이면 UNSUPPORTED_PROTOCOL 에러."""
        with pytest.raises(AppException) as exc_info:
            node_config_service.build_set_protocol("AA:BB:CC:DD:EE:01", "INVALID_PROTO")

        assert exc_info.value.error_code == DeviceErrorCode.UNSUPPORTED_PROTOCOL

    def test_build_set_interval_success(self, node_config_service: NodeConfigService):
        """유효한 범위의 interval_sec로 SET_INTERVAL 명령을 빌드하면 Command가 반환된다."""
        result = node_config_service.build_set_interval("AA:BB:CC:DD:EE:01", 30)

        assert result.type == "SET_INTERVAL"
        assert result.target == "AA:BB:CC:DD:EE:01"
        assert "interval_sec" in result.payload
        assert result.payload["interval_sec"] == 30

    def test_build_set_interval_out_of_range(self, node_config_service: NodeConfigService):
        """interval_sec가 5~3600 범위를 벗어나면 INTERVAL_OUT_OF_RANGE 에러."""
        # 최솟값 미만 (4 < 5)
        with pytest.raises(AppException) as exc_info:
            node_config_service.build_set_interval("AA:BB:CC:DD:EE:01", 4)
        assert exc_info.value.error_code == DeviceErrorCode.INTERVAL_OUT_OF_RANGE

        # 최댓값 초과 (3601 > 3600)
        with pytest.raises(AppException) as exc_info:
            node_config_service.build_set_interval("AA:BB:CC:DD:EE:01", 3601)
        assert exc_info.value.error_code == DeviceErrorCode.INTERVAL_OUT_OF_RANGE
