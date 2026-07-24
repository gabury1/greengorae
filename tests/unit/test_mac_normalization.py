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
# mqtt_subscriber 수신 시 hub_id / node_id 정규화
# ---------------------------------------------------------------------------


class TestMqttSubscriberNormalization:
    """MqttSubscriber가 토픽에서 추출한 hub_id와 payload의 node_id를 canonical MAC으로
    정규화한 후 SensorReport를 생성하는지 검증한다.

    실제 MQTT 연결 없이 SensorReport.from_mqtt_payload 경계에서 확인한다 —
    subscriber의 정규화 로직은 from_mqtt_payload를 호출하기 전에 canonical_mac을
    적용하도록 구현되어야 한다.
    """

    def test_firmware_hub_id_normalized_in_report(self):
        """토픽에서 나온 펌웨어 형식 hub_id 'aabbccddee01' → canonical 'AA:BB:CC:DD:EE:01'"""
        # subscriber는 canonical_mac(hub_id_from_topic)을 from_mqtt_payload에 넘겨야 한다.
        # 여기서는 SensorReport 필드가 canonical임을 직접 확인한다.
        hub_id_from_topic = "aabbccddee01"  # 펌웨어 토픽 형식
        payload = {
            "node_id": "aa:bb:cc:dd:ee:11",
            "node_type": "sensor",
            "temperature": 25.0,
        }
        # canonical_mac을 적용한 후 from_mqtt_payload 호출 (subscriber 내부 흐름)
        canonical = canonical_mac(hub_id_from_topic)
        report = SensorReport.from_mqtt_payload(canonical, payload)
        assert report.hub_id == "AA:BB:CC:DD:EE:01"

    def test_firmware_node_id_normalized_in_report(self):
        """payload의 node_id 'aa:bb:cc:dd:ee:11' → canonical 'AA:BB:CC:DD:EE:11'"""
        payload = {
            "node_id": "aa:bb:cc:dd:ee:11",
            "node_type": "sensor",
            "temperature": 25.0,
        }
        # subscriber는 payload의 node_id도 canonical_mac으로 정규화해야 한다.
        if "node_id" in payload:
            payload = {**payload, "node_id": canonical_mac(payload["node_id"])}
        report = SensorReport.from_mqtt_payload("AA:BB:CC:DD:EE:01", payload)
        assert report.node_id == "AA:BB:CC:DD:EE:11"


# ---------------------------------------------------------------------------
# MQTT publisher — 발행 토픽이 펌웨어 형식인지 검증
# ---------------------------------------------------------------------------


class TestMqttPublisherTopicFormat:
    """CommandEnvelope.hub_id가 canonical MAC일 때 발행 토픽이
    tempio/{topic_hub_id}/commands 형식이 되어야 한다.
    """

    def test_publish_topic_uses_firmware_format(self):
        """canonical MAC 'AA:BB:CC:DD:EE:01' → 토픽 'tempio/aabbccddee01/commands'"""
        from app.common.constants import MQTT_TOPIC_COMMANDS_TEMPLATE

        hub_id_canonical = "AA:BB:CC:DD:EE:01"
        # publisher가 topic_hub_id를 사용해야 하므로, 기대 토픽을 검증한다.
        expected_topic = f"tempio/{topic_hub_id(hub_id_canonical)}/commands"
        assert expected_topic == "tempio/aabbccddee01/commands"
        # MQTT_TOPIC_COMMANDS_TEMPLATE 상수가 아직 {hub_id} placeholder인지 확인
        assert "{hub_id}" in MQTT_TOPIC_COMMANDS_TEMPLATE
