"""ReportService 이중기록 테스트.

MQTT 리포트는 runtime.sensor_reports(수신 원본)와 public.sensor_readings
(대시보드/알고리즘이 읽는 도메인 테이블) 양쪽에 기록되어야 한다.
기존엔 runtime에만 저장되어 대시보드 센서 로그가 비어 있었다 (runtime→public 전환 안건).
"""

from datetime import datetime, timezone
from uuid import uuid4

from app.core.domain.models.device.node import Node
from app.core.domain.services.device.report_service import ReportService
from app.core.ports.contracts.sensor_report import SensorReport


def _node(node_id):
    return Node(
        id=node_id,
        aircon_id=None,
        hub_id=uuid4(),
        name=None,
        mac_address="AA:BB:CC:DD:EE:11",
        node_type="SENSOR_NODE",
        firmware_version="1.0.0",
        install_location=None,
        install_note=None,
        status="ONLINE",
        last_seen_at=None,
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )


class FakeRepo:
    def __init__(self):
        self.reports = []
        self.readings = []

    def save_report(self, report):
        self.reports.append(report)

    def save_sensor_reading(self, node_id, temperature, humidity, extra, measured_at):
        self.readings.append(
            {
                "node_id": node_id,
                "temperature": temperature,
                "humidity": humidity,
                "extra": extra,
                "measured_at": measured_at,
            }
        )


class FakeRegistration:
    def __init__(self, node, fail=False):
        self.node = node
        self.fail = fail
        # 한 execute 안에서 시각을 몇 번 읽었는지 재기 위해 받은 값을 모은다(clock 규약 §2).
        self.seen_now: list = []

    def upsert_hub(self, mac, *, now):
        if self.fail:
            raise RuntimeError("registration failed")
        self.seen_now.append(now)

    def upsert_node(self, hub_mac, node_mac, node_type, *, now):
        if self.fail:
            raise RuntimeError("registration failed")
        self.seen_now.append(now)
        return self.node


def _report(**overrides) -> SensorReport:
    base = {
        "hub_id": "AA:BB:CC:DD:EE:01",
        "node_id": "AA:BB:CC:DD:EE:11",
        "node_type": "SENSOR_NODE",
        "temperature": 25.3,
        "humidity": 47.0,
        "lux": 310.0,
        "timestamp": datetime.now(timezone.utc),
    }
    base.update(overrides)
    return SensorReport(**base)


def test_sensor_report_writes_public_reading():
    node_id = uuid4()
    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(node_id)))

    service.process_report(_report())

    assert len(repo.reports) == 1  # runtime 기록 유지
    assert len(repo.readings) == 1  # public 기록 추가
    reading = repo.readings[0]
    assert reading["node_id"] == node_id
    assert reading["temperature"] == 25.3
    assert reading["humidity"] == 47.0
    assert reading["extra"] == {"illuminance_lux": 310.0}


def test_health_report_without_temperature_skips_public_reading():
    """IR 노드 헬스 리포트(측정값 없음)는 public에 기록하지 않는다."""
    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(uuid4())))

    service.process_report(
        _report(
            node_type="IR_NODE",
            temperature=None,
            humidity=None,
            lux=None,
        )
    )

    assert len(repo.reports) == 1
    assert repo.readings == []


def test_humidity_out_of_range_skips_public_reading_but_keeps_runtime():
    """값 규칙(SensorReading.ensure_humidity)이 실제로 걸린다 — 저장소가 아니라 여기서.

    범위 밖 습도는 public 기록 실패로 삼켜진다(회귀: 잘못된 센서값이 파이프라인 전체를
    멈추면 안 된다는 기존 방침과 같다). runtime 기록은 그대로 보존된다.
    """
    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(uuid4())))

    service.process_report(_report(humidity=150.0))

    assert len(repo.reports) == 1
    assert repo.readings == []


def test_valid_reading_round_trips_through_entity_without_precision_loss():
    """엔티티(Decimal)를 거쳐도 저장소로 나가는 값은 기존과 같은 float다."""
    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(uuid4())))

    service.process_report(_report(temperature=25.3, humidity=47.0))

    reading = repo.readings[0]
    assert reading["temperature"] == 25.3
    assert reading["humidity"] == 47.0
    assert isinstance(reading["temperature"], float)


def test_registration_failure_still_saves_runtime_only():
    """자동등록 실패 시 node UUID를 모르므로 public은 스킵, runtime은 저장."""
    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(uuid4()), fail=True))

    service.process_report(_report())

    assert len(repo.reports) == 1
    assert repo.readings == []


def test_seq_and_reset_anomaly_stored_in_extra():
    """TG-162: 노드 계측 메타(seq·reset_anomaly)가 sensor_readings.extra에 저장된다."""
    node_id = uuid4()
    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(node_id)))

    service.process_report(_report(seq=42, reset_anomaly=True))

    extra = repo.readings[0]["extra"]
    assert extra["seq"] == 42
    assert extra["reset_anomaly"] is True
    assert extra["illuminance_lux"] == 310.0  # 기존 필드 공존


def test_seq_anomaly_absent_when_not_reported():
    """seq/reset_anomaly 미보고 시 extra에 안 들어간다(하위호환)."""
    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(uuid4())))

    service.process_report(_report())

    assert repo.readings[0]["extra"] == {"illuminance_lux": 310.0}


def _obs_events(caplog):
    """caplog 레코드에서 _obs 관측 이벤트명만 뽑는다."""
    return [rec._obs["event"] for rec in caplog.records if hasattr(rec, "_obs")]


def test_sensor_node_report_logs_sensor_reading_event(caplog):
    """온도 있는 센서노드 리포트는 여전히 sensor_reading 로그로 찍힌다(회귀)."""
    import logging

    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(uuid4())))

    with caplog.at_level(logging.INFO):
        service.process_report(_report())

    events = _obs_events(caplog)
    assert "sensor_reading" in events
    assert "node_status" not in events


def test_ir_node_health_report_logs_node_status_event(caplog):
    """온도 없는 IR 노드 생존신호는 node_status 로그로 찍힌다(sensor_reading 아님)."""
    import logging

    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(uuid4())))

    with caplog.at_level(logging.INFO):
        service.process_report(
            _report(
                node_type="IR_NODE",
                temperature=None,
                humidity=None,
                lux=None,
            )
        )

    events = _obs_events(caplog)
    assert "node_status" in events
    assert "sensor_reading" not in events


def test_from_mqtt_payload_parses_seq_and_reset_anomaly():
    """TG-162: MQTT payload의 seq/reset_anomaly가 SensorReport로 자동 파싱된다."""
    data = {
        "node_id": "AA:BB:CC:DD:EE:11",
        "node_type": "sensor",
        "temperature": 25.0,
        "seq": 7,
        "reset_anomaly": True,
    }
    report = SensorReport.from_mqtt_payload("AA:BB:CC:DD:EE:01", data)

    assert report.seq == 7
    assert report.reset_anomaly is True
