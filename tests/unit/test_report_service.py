"""ReportService 이중기록 테스트.

MQTT 리포트는 runtime.sensor_reports(수신 원본)와 public.sensor_readings
(대시보드/알고리즘이 읽는 도메인 테이블) 양쪽에 기록되어야 한다.
기존엔 runtime에만 저장되어 대시보드 센서 로그가 비어 있었다 (runtime→public 전환 안건).
"""

from datetime import datetime, timezone
from uuid import uuid4

from app.core.domain.models.device import Node
from app.core.domain.services.report_service import ReportService
from app.core.ports.models import SensorReport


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

    def upsert_hub(self, mac):
        if self.fail:
            raise RuntimeError("registration failed")

    def upsert_node(self, hub_mac, node_mac, node_type):
        if self.fail:
            raise RuntimeError("registration failed")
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

    service.process_report(_report(node_type="IR_NODE", temperature=None, humidity=None, lux=None))

    assert len(repo.reports) == 1
    assert repo.readings == []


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


def _obs_payload(caplog, event):
    """caplog에서 특정 관측 이벤트의 payload를 꺼낸다."""
    for rec in caplog.records:
        if hasattr(rec, "_obs") and rec._obs["event"] == event:
            return rec._obs["payload"]
    raise AssertionError(f"{event} 이벤트가 로그에 없다")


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
        service.process_report(_report(node_type="IR_NODE", temperature=None, humidity=None, lux=None))

    events = _obs_events(caplog)
    assert "node_status" in events
    assert "sensor_reading" not in events


def test_node_status_log_carries_seq_and_reset_anomaly(caplog):
    """IR 노드는 public 기록을 안 타므로 seq·reset_anomaly가 로그에만 남는다.

    이게 없으면 브라운아웃/crash-loop/전원차단을 원격에서 구분할 수 없다
    (2026-07-24 I1 급사 시 사인 판별 불가).
    """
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
                seq=42,
                reset_anomaly=True,
            )
        )

    payload = _obs_payload(caplog, "node_status")
    assert payload["seq"] == 42
    assert payload["reset_anomaly"] is True


def test_node_status_log_keeps_reset_anomaly_false(caplog):
    """reset_anomaly=False는 falsy지만 반드시 남아야 한다.

    truthiness로 거르면(`if report.reset_anomaly:`) "정상 보고"와 "구펌웨어 미보고"가
    똑같이 사라져, false→true 전이라는 브라운아웃 신호 자체를 못 본다.
    """
    import logging

    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(uuid4())))

    with caplog.at_level(logging.INFO):
        service.process_report(
            _report(node_type="IR_NODE", temperature=None, humidity=None, lux=None, seq=0, reset_anomaly=False)
        )

    payload = _obs_payload(caplog, "node_status")
    assert payload["seq"] == 0
    assert payload["reset_anomaly"] is False


def test_node_status_log_omits_meta_when_not_reported(caplog):
    """미보고 시 키 자체가 없어야 한다 — 구펌웨어 노드에 가짜 0/False를 만들지 않는다."""
    import logging

    repo = FakeRepo()
    service = ReportService(repo=repo, device_registration=FakeRegistration(_node(uuid4())))

    with caplog.at_level(logging.INFO):
        service.process_report(_report(node_type="IR_NODE", temperature=None, humidity=None, lux=None))

    payload = _obs_payload(caplog, "node_status")
    assert "seq" not in payload
    assert "reset_anomaly" not in payload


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
