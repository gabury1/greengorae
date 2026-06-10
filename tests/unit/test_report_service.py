"""ReportService 이중기록 테스트.

MQTT 리포트는 runtime.sensor_reports(수신 원본)와 public.sensor_readings
(대시보드/알고리즘이 읽는 도메인 테이블) 양쪽에 기록되어야 한다.
기존엔 runtime에만 저장되어 대시보드 센서 로그가 비어 있었다 (runtime→public 전환 안건).
"""

from datetime import datetime, timezone
from uuid import uuid4

from app.core.domain.models.device import Hub, Node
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
