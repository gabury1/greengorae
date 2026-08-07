"""MAC 정규화 유틸 및 펌웨어 MQTT 계약 수신 정규화 테스트.

실펌웨어 근거 (검증된 C++ 코드):
  - hub_id: MAC 콜론 제거+소문자 "aabbccddeeff"  (hub_id.cpp)
  - node_id: BLE MAC 소문자+콜론 "aa:bb:cc:dd:ee:ff"  (ble_data.cpp)
  - node_type: "sensor" / "ir"  소문자  (DB CHECK 'SENSOR_NODE'/'IR_NODE' 위반 → 즉사)
  - cmd_ack: {"type":"cmd_ack","node_id":"...","cmd_id":N,"success":true(bool)}

서버/seed는 canonical MAC(대문자+콜론)과 대문자 node_type을 쓴다.
"""

from app.common.mac import canonical_mac, topic_hub_id
from app.core.ports.contracts.sensor_report import SensorReport


# ---------------------------------------------------------------------------
# canonical_mac
# ---------------------------------------------------------------------------


class TestCanonicalMac:
    def test_lowercase_no_colon_to_canonical(self):
        """펌웨어 hub_id 형식 'aabbccddeeff' → 'AA:BB:CC:DD:EE:FF'"""
        assert canonical_mac("aabbccddeeff") == "AA:BB:CC:DD:EE:FF"

    def test_lowercase_with_colon_to_canonical(self):
        """펌웨어 node_id 형식 'aa:bb:cc:dd:ee:ff' → 'AA:BB:CC:DD:EE:FF'"""
        assert canonical_mac("aa:bb:cc:dd:ee:ff") == "AA:BB:CC:DD:EE:FF"

    def test_already_canonical_unchanged(self):
        """이미 canonical 형식은 그대로 반환"""
        assert canonical_mac("AA:BB:CC:DD:EE:FF") == "AA:BB:CC:DD:EE:FF"

    def test_seed_mac_unchanged(self):
        """seed(seed-live.sh)의 MAC 'AA:BB:CC:DD:EE:01' → canonical 유지"""
        assert canonical_mac("AA:BB:CC:DD:EE:01") == "AA:BB:CC:DD:EE:01"

    def test_non_mac_string_returned_as_is(self):
        """비MAC 식별자(12자 미만 hex 아님)는 입력 그대로 반환해 보호"""
        assert canonical_mac("not-a-mac") == "not-a-mac"

    def test_non_mac_too_short_returned_as_is(self):
        """11자리 hex — 짧아서 MAC이 아님, 그대로 반환"""
        assert canonical_mac("aabbccddee1") == "aabbccddee1"

    def test_mixed_case_with_colon(self):
        """혼합 대소문자 + 콜론도 canonical로 정규화"""
        assert canonical_mac("Aa:Bb:Cc:Dd:Ee:Ff") == "AA:BB:CC:DD:EE:FF"


# ---------------------------------------------------------------------------
# topic_hub_id
# ---------------------------------------------------------------------------


class TestTopicHubId:
    def test_canonical_to_topic_format(self):
        """canonical MAC → 펌웨어 토픽 형식 (콜론 제거 + 소문자)"""
        assert topic_hub_id("AA:BB:CC:DD:EE:FF") == "aabbccddeeff"

    def test_seed_mac_to_topic_format(self):
        """seed MAC 'AA:BB:CC:DD:EE:01' → 'aabbccddee01'"""
        assert topic_hub_id("AA:BB:CC:DD:EE:01") == "aabbccddee01"

    def test_canonical_to_topic_roundtrip(self):
        """canonical_mac → topic_hub_id 라운드트립이 항상 일관됨"""
        raw = "aa:bb:cc:dd:ee:ff"
        assert topic_hub_id(canonical_mac(raw)) == "aabbccddeeff"


# ---------------------------------------------------------------------------
# SensorReport.from_mqtt_payload — node_type 소문자 → 대문자 매핑
# ---------------------------------------------------------------------------


class TestSensorReportFromMqttPayload:
    def test_lowercase_sensor_mapped_to_sensor_node(self):
        """펌웨어 node_type 'sensor' → 'SENSOR_NODE'"""
        report = SensorReport.from_mqtt_payload(
            "aabbccddee01",
            {"node_id": "aa:bb:cc:dd:ee:11", "node_type": "sensor", "temperature": 25.0},
        )
        assert report.node_type == "SENSOR_NODE"

    def test_lowercase_ir_mapped_to_ir_node(self):
        """펌웨어 node_type 'ir' → 'IR_NODE'"""
        report = SensorReport.from_mqtt_payload(
            "aabbccddee01",
            {"node_id": "aa:bb:cc:dd:ee:12", "node_type": "ir", "battery_voltage": 3.7},
        )
        assert report.node_type == "IR_NODE"

    def test_uppercase_sensor_node_unchanged(self):
        """이미 대문자인 'SENSOR_NODE'는 그대로 유지"""
        report = SensorReport.from_mqtt_payload(
            "AA:BB:CC:DD:EE:01",
            {"node_id": "AA:BB:CC:DD:EE:11", "node_type": "SENSOR_NODE", "temperature": 25.0},
        )
        assert report.node_type == "SENSOR_NODE"

    def test_uppercase_ir_node_unchanged(self):
        """이미 대문자인 'IR_NODE'는 그대로 유지"""
        report = SensorReport.from_mqtt_payload(
            "AA:BB:CC:DD:EE:01",
            {"node_id": "AA:BB:CC:DD:EE:12", "node_type": "IR_NODE"},
        )
        assert report.node_type == "IR_NODE"


# ---------------------------------------------------------------------------
# mqtt_subscriber 수신 시 hub_id / node_id 정규화, MQTT publisher 발행 토픽 형식
#
# 실물(MqttSubscriber._handle_message / MqttPublisher.publish_commands)을 태우는
# 테스트로 옮겼다:
#   - tests/unit/test_mqtt_subscriber_hub_status.py
#       test_firmware_hub_id_normalized_via_report_callback
#       test_firmware_node_id_normalized_via_report_callback
#   - tests/unit/test_mqtt_publisher_topic_format.py
#       TestMqttPublisherTopicFormat.test_publish_topic_uses_firmware_format
# ---------------------------------------------------------------------------
