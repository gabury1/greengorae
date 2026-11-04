"""펌웨어 MQTT 계약 수신 정규화 테스트. MAC 표기를 접는 규칙은 test_mac_address_value_object.py 가 잰다.

실펌웨어 근거 (검증된 C++ 코드):
  - hub_id: MAC 콜론 제거+소문자 "aabbccddeeff"  (hub_id.cpp)
  - node_id: BLE MAC 소문자+콜론 "aa:bb:cc:dd:ee:ff"  (ble_data.cpp)
  - node_type: "sensor" / "ir"  소문자  (DB CHECK 'SENSOR_NODE'/'IR_NODE' 위반 → 즉사)
  - cmd_ack: {"type":"cmd_ack","node_id":"...","cmd_id":N,"success":true(bool)}

서버/seed는 canonical MAC(대문자+콜론)과 대문자 node_type을 쓴다.
"""

from app.core.ports.contracts.sensor_report import SensorReport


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
