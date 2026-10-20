"""ReportService 테스트 — 수신 원본 로그 + 도메인 시계열.

2026-08-03 전에는 "이중기록"(runtime.sensor_reports + public.sensor_readings)을 쟀다.
그 테이블을 걷으면서 **원본의 유일한 사본이 구조화 로그(로키)** 가 됐다 — 그래서 여기서
재는 것도 "runtime 에 남았나" 에서 **"로그 페이로드에 실렸나"** 로 옮겼다.

NOTE 이 그물이 없으면 페이로드에서 필드를 하나 빼도 아무도 모르고, 그 순간 그 값은
**어디에도 안 남는다**(백로그 I·H). 계약(`SensorReport`)의 계측 필드가 전부 실리는지를
`test_every_measured_field_reaches_the_log_payload` 가 계약에서 직접 읽어 잰다 —
새 필드가 계약에 생기면 그 테스트가 먼저 빨개진다.
"""

from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID, uuid4

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.services.device.report_service import ReportService
from app.core.ports.contracts.sensor_report import SensorReport


def _node(node_id, *, aircon_id=None):
    return Node(
        id=node_id,
        aircon_id=aircon_id,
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


def _hub(*, store_id=None):
    return Hub(
        id=uuid4(),
        store_id=store_id,
        name="AA:BB:CC:DD:EE:01",
        mac_address="AA:BB:CC:DD:EE:01",
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )


def _aircon(*, store_id, zone_id):
    return Aircon(
        id=uuid4(),
        store_id=store_id,
        zone_id=zone_id,
        name="I1",
        brand="WINIA",
        protocol="TCL112AC",
        created_at=datetime.now(timezone.utc),
        updated_at=datetime.now(timezone.utc),
    )


class FakeAirconRepo:
    """`find` 만 쓴다 — 실 어댑터처럼 매장 경계 밖 에어컨은 None 이다."""

    def __init__(self, *aircons, fail=False):
        self.aircons = {a.id: a for a in aircons}
        self.fail = fail
        self.calls: list = []

    def find(self, *, store_id, aircon_id, for_update=False):
        self.calls.append((store_id, aircon_id))
        if self.fail:
            raise RuntimeError("aircon lookup failed")
        aircon = self.aircons.get(aircon_id)
        if aircon is None or aircon.store_id != store_id:
            return None
        return aircon


class FakeRepo:
    def __init__(self):
        self.readings = []

    def create(self, reading):
        # 배치표 §8 C 슬롯 — 포트가 **엔티티 자체**를 받는다. 전에는 스칼라 다섯
        # (`node_id, temperature, humidity, extra, measured_at`)이라 엔티티가 만든
        # `id`(uuid7)와 `created_at` 이 이 경계에서 버려졌다. 엔티티를 그대로 담아
        # 아래 테스트들이 무엇이 왔는지 직접 잰다.
        self.readings.append(reading)
        return reading


class FakeRegistration:
    def __init__(self, node, fail=False, hub=None):
        self.node = node
        self.fail = fail
        self.hub = hub if hub is not None else _hub()
        # 한 execute 안에서 시각을 몇 번 읽었는지 재기 위해 받은 값을 모은다(clock 규약 §2).
        self.seen_now: list = []

    def upsert_hub_and_node(self, hub_mac, node_mac, node_type, *, now):
        if self.fail:
            raise RuntimeError("registration failed")
        self.seen_now.append(now)
        return self.hub, self.node


class RecordingUnitOfWork:
    """`UnitOfWork` 대역 — 몇 번 열렸는지와 블록이 어떻게 끝났는지(예외 유무)를 남긴다.

    fake 저장소는 되돌릴 트랜잭션이 없다. 여기서 재는 것은 "실패가 경계까지 올라가
    롤백 신호가 됐나"까지고, 실제 롤백은 실 DB 통합 테스트가 잰다.
    """

    def __init__(self):
        self.entered = 0
        self.is_open = False
        self.exits: list = []

    def __enter__(self) -> "RecordingUnitOfWork":
        assert not self.is_open, "UnitOfWork 가 이미 열려 있다"
        self.is_open = True
        self.entered += 1
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.is_open = False
        self.exits.append(exc_type)


def _payload(caplog):
    """`process_report` 가 남긴 수신 로그의 payload. 없으면 실패한다.

    "로그를 남겼나" 가 아니라 **무엇을 남겼나**를 재려고 payload 를 통째로 돌려준다 —
    이 dict 가 곧 원본의 유일한 사본이다.
    """
    hits = [
        r for r in caplog.records if getattr(r, "_obs", {}).get("event") in ("sensor_reading", "node_status")
    ]
    assert len(hits) == 1, f"수신 로그가 1건이 아니다: {len(hits)}"
    return hits[0]._obs["payload"]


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


def test_sensor_report_writes_public_reading(caplog):
    node_id = uuid4()
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(node_id)),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    with caplog.at_level("INFO"):
        service.process_report(_report())

    assert _payload(caplog)["node_id"] == "AA:BB:CC:DD:EE:11"  # 원본은 로그에 남는다
    assert len(repo.readings) == 1  # public 기록
    reading = repo.readings[0]
    assert reading.node_id == node_id
    assert reading.temperature == Decimal("25.3")
    assert reading.humidity == Decimal("47.0")
    assert reading.extra == {"illuminance_lux": 310.0}


def test_public_reading_carries_the_entitys_own_identity_and_created_at():
    """포트로 나가는 것은 **엔티티가 만든 식별자·기록시각**이다 — 스칼라 왕복이 아니다.

    전 계약(`save_sensor_reading(node_id, temperature, humidity, extra, measured_at)`)
    에서는 이 둘이 경계에서 사라져 어댑터가 `uuid7()` 을 한 번 더 불렀다. 저장된 id 가
    엔티티의 id 와 같다는 보장이 계약 어디에도 없었다.
    NOTE 여기서 재는 것은 "경계를 넘어온다"까지다 — 그 값이 실제로 INSERT 되는지는
    래칫(`_CANON_CRUD_ADAPTERS` 의 C 대조)과 실 DB 쪽이 잰다.
    """
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    service.process_report(_report())

    reading = repo.readings[0]
    assert isinstance(reading.id, UUID)
    assert reading.created_at.tzinfo is not None
    # `measured_at` 은 노드 시계가 아니라 서버 수신 시각이다(SensorReport 계약).
    assert reading.measured_at.tzinfo is not None


def test_health_report_without_temperature_skips_public_reading():
    """IR 노드 헬스 리포트(측정값 없음)는 public에 기록하지 않는다."""
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    service.process_report(
        _report(
            node_type="IR_NODE",
            temperature=None,
            humidity=None,
            lux=None,
        )
    )

    assert repo.readings == []


def test_humidity_out_of_range_skips_public_reading_but_keeps_the_log(caplog):
    """값 규칙(SensorReading.ensure_humidity)이 실제로 걸린다 — 저장소가 아니라 여기서.

    범위 밖 습도는 public 기록 실패로 삼켜진다(회귀: 잘못된 센서값이 파이프라인 전체를
    멈추면 안 된다는 기존 방침과 같다). **원본 로그는 그대로 남는다** — 삼켜진 값을
    되찾을 곳이 이제 그것뿐이라 이 어서션이 전보다 무겁다.
    """
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    with caplog.at_level("INFO"):
        service.process_report(_report(humidity=150.0))

    assert _payload(caplog)["humidity_pct"] == 150.0
    assert repo.readings == []


def test_valid_reading_round_trips_through_entity_without_precision_loss():
    """wire 의 float 이 엔티티의 `Decimal` 로 정확히 온다 — 이진부동소수 오차가 안 낀다.

    전에는 저장소가 스칼라를 받아 서비스가 `float(reading.temperature)` 로 되돌렸고,
    이 테스트도 그 float 을 쟀다. 이제 포트가 엔티티를 받으므로 저장소로 나가는 것은
    `Decimal` 이다 — `Decimal(str(25.3))` 이라 `25.3` 이 그대로 남는다
    (`Decimal(25.3)` 이었다면 `25.30000000000000071...` 이 된다).
    """
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    service.process_report(_report(temperature=25.3, humidity=47.0))

    reading = repo.readings[0]
    assert isinstance(reading.temperature, Decimal)
    assert str(reading.temperature) == "25.3"
    assert str(reading.humidity) == "47.0"


def test_registration_failure_still_logs_the_raw_report(caplog):
    """자동등록 실패 시 node UUID를 모르므로 public은 스킵 — 원본 로그는 남는다.

    로그는 자동등록 뒤에 찍히지만 등록 실패는 삼켜지므로 줄은 남는다. 등록 예외가 로그
    앞에서 새어 나가면 그 리포트는 어디에도 안 남는다.
    """
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4()), fail=True),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    with caplog.at_level("INFO"):
        service.process_report(_report())

    assert _payload(caplog)["hub_id"] == "AA:BB:CC:DD:EE:01"
    assert repo.readings == []


def test_node_hub_mismatch_does_not_kill_the_mqtt_receive_loop(caplog):
    """`upsert_hub_and_node` 가 `NODE_HUB_MISMATCH` 를 던져도 리포트 수신 파이프라인은 안 죽는다.

    이 시나리오는 다른 허브가 이미 주인인 MAC 이 재보고했을 때다
    (`DeviceAssignmentService.upsert_hub_and_node`). 기존
    게이트 거부와 같은 `except Exception` 이 삼키므로, 이 예외도 `RuntimeError` 와 똑같이
    파이프라인을 멈추지 않아야 한다 — node 만 `None` 이 되어 리딩이 스킵될 뿐, 수신 원본은
    로그로 남는다.
    """

    class _MismatchingRegistration:
        def upsert_hub_and_node(self, hub_mac, node_mac, node_type, *, now):
            raise AppException(DeviceErrorCode.NODE_HUB_MISMATCH)

    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=_MismatchingRegistration(),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    with caplog.at_level("INFO"):
        service.process_report(_report())  # 죽지 않아야 한다

    assert _payload(caplog)["hub_id"] == "AA:BB:CC:DD:EE:01"
    assert repo.readings == []  # node 를 못 얻었으니 리딩은 스킵


def test_seq_and_reset_anomaly_stored_in_extra():
    """TG-162: 노드 계측 메타(seq·reset_anomaly)가 sensor_readings.extra에 저장된다."""
    node_id = uuid4()
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(node_id)),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    service.process_report(_report(seq=42, reset_anomaly=True))

    extra = repo.readings[0].extra
    assert extra["seq"] == 42
    assert extra["reset_anomaly"] is True
    assert extra["illuminance_lux"] == 310.0  # 기존 필드 공존


def test_seq_anomaly_absent_when_not_reported():
    """seq/reset_anomaly 미보고 시 extra에 안 들어간다(하위호환)."""
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    service.process_report(_report())

    assert repo.readings[0].extra == {"illuminance_lux": 310.0}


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
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    with caplog.at_level(logging.INFO):
        service.process_report(_report())

    events = _obs_events(caplog)
    assert "sensor_reading" in events
    assert "node_status" not in events


def test_ir_node_health_report_logs_node_status_event(caplog):
    """온도 없는 IR 노드 생존신호는 node_status 로그로 찍힌다(sensor_reading 아님)."""
    import logging

    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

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


def test_node_status_log_carries_seq_and_reset_anomaly(caplog):
    """IR 노드는 public 기록을 안 타므로 seq·reset_anomaly가 로그에만 남는다.

    이게 없으면 브라운아웃/crash-loop/전원차단을 원격에서 구분할 수 없다
    (2026-07-24 I1 급사 시 사인 판별 불가).
    """
    import logging

    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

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
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    with caplog.at_level(logging.INFO):
        service.process_report(
            _report(
                node_type="IR_NODE", temperature=None, humidity=None, lux=None, seq=0, reset_anomaly=False
            )
        )

    payload = _obs_payload(caplog, "node_status")
    assert payload["seq"] == 0
    assert payload["reset_anomaly"] is False


def test_node_status_log_omits_meta_when_not_reported(caplog):
    """미보고 시 키 자체가 없어야 한다 — 구펌웨어 노드에 가짜 0/False를 만들지 않는다."""
    import logging

    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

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


def test_every_measured_field_reaches_the_log_payload(caplog):
    """계약이 나르는 계측 필드가 **하나도 빠짐없이** 로그 페이로드에 실린다.

    기대값을 손으로 나열하지 않고 **계약(`SensorReport`)에서 직접 읽는다.** 손으로 적으면
    계약에 필드가 늘 때 이 테스트가 조용히 그것을 안 보게 되고, 그 필드는 어디에도 안 남는다
    (2026-08-03 `runtime.sensor_reports` 를 걷은 뒤로 로그가 원본의 유일한 사본이다).

    NOTE 여기서 재는 것은 **도달**이지 이름이 아니다. 페이로드 키 이름은 계약 필드명과 다를 수
    있어(`temperature` → `temperature_c` · `humidity` → `humidity_pct`) 아래 지도가 그 차이를
    적는다. 지도에 없는 새 계약 필드가 생기면 이 테스트가 `KeyError` 로 먼저 터진다.
    """
    # 계약 필드 → 페이로드 키. 값이 None 이면 "이 필드는 페이로드로 안 나간다"는 서명이다.
    contract_to_payload = {
        "hub_id": "hub_id",
        "node_id": "node_id",
        "temperature": "temperature_c",
        "humidity": "humidity_pct",
        "lux": "lux",
        "battery_voltage": "battery_voltage",
        "ble_rssi": "ble_rssi",
        "wifi_rssi": "wifi_rssi",
        "free_heap": "free_heap",
        "uptime_ms": "uptime_ms",
        "seq": "seq",
        "reset_anomaly": "reset_anomaly",
        # 아래 둘은 일부러 안 싣는다.
        #  · node_type — 자동등록이 `nodes.node_type` 으로 정규화해 DB 가 진다.
        #  · timestamp — 로그 envelope 의 `timestamp` 와 겹친다(수신 시각).
        "node_type": None,
        "timestamp": None,
    }
    declared = set(SensorReport.model_fields)
    assert declared == set(contract_to_payload), (
        "`SensorReport` 계약이 바뀌었다 — 새 필드를 페이로드에 실을지 정하고 위 지도를 갱신하라.\n"
        f"계약에만: {sorted(declared - set(contract_to_payload))}\n"
        f"지도에만: {sorted(set(contract_to_payload) - declared)}"
    )

    full = _report(
        battery_voltage=3.71,
        ble_rssi=-60,
        wifi_rssi=-52,
        free_heap=120_000,
        uptime_ms=987_654,
        seq=42,
        reset_anomaly=True,
    )
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    with caplog.at_level("INFO"):
        service.process_report(full)

    payload = _payload(caplog)
    missing = [
        field
        for field, key in contract_to_payload.items()
        if key is not None and getattr(full, field) is not None and key not in payload
    ]
    assert missing == [], f"계약이 나른 값이 로그에 안 실렸다: {missing} — 그 값은 이제 어디에도 안 남는다"
    assert payload["battery_voltage"] == 3.71
    assert payload["free_heap"] == 120_000
    assert payload["uptime_ms"] == 987_654
    assert payload["ble_rssi"] == -60 and payload["wifi_rssi"] == -52


# ────────────────────────────────────────────────────────────────────────────
# 저장 순간의 존 — 노드를 옮겨도 옛 기록은 옛 존에 남게 하는 칸
# ────────────────────────────────────────────────────────────────────────────


def _zone_service(*, hub_store_id, aircon=None, node_aircon_id=None, aircon_repo=None):
    """허브 매장·에어컨·노드 페어링을 정해 둔 서비스와 저장소 대역을 돌려준다."""
    repo = FakeRepo()
    aircons = aircon_repo if aircon_repo is not None else FakeAirconRepo(*([aircon] if aircon else []))
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(
            _node(uuid4(), aircon_id=node_aircon_id), hub=_hub(store_id=hub_store_id)
        ),
        aircon_repository=aircons,
        unit_of_work=RecordingUnitOfWork(),
    )
    return service, repo, aircons


def test_paired_node_reading_records_the_zone_of_its_aircon():
    """페어링된 노드의 리딩은 그 에어컨이 지금 배정된 존을 적는다 — 허브 매장 경계로 찾는다."""
    store_id, zone_id = uuid4(), uuid4()
    aircon = _aircon(store_id=store_id, zone_id=zone_id)
    service, repo, aircons = _zone_service(hub_store_id=store_id, aircon=aircon, node_aircon_id=aircon.id)

    service.process_report(_report())

    assert repo.readings[0].zone_id == zone_id
    assert aircons.calls == [(store_id, aircon.id)]


def test_unpaired_node_reading_is_stored_without_a_zone():
    """에어컨에 안 물린 노드의 리딩도 저장한다 — 존만 비운다. 에어컨 조회는 안 한다."""
    service, repo, aircons = _zone_service(hub_store_id=uuid4())

    service.process_report(_report())

    assert len(repo.readings) == 1
    assert repo.readings[0].zone_id is None
    assert aircons.calls == []


def test_aircon_without_a_zone_leaves_the_reading_zone_empty():
    store_id = uuid4()
    aircon = _aircon(store_id=store_id, zone_id=None)
    service, repo, _ = _zone_service(hub_store_id=store_id, aircon=aircon, node_aircon_id=aircon.id)

    service.process_report(_report())

    assert len(repo.readings) == 1
    assert repo.readings[0].zone_id is None


def test_hub_without_a_store_leaves_the_reading_zone_empty():
    """허브가 매장에 안 붙어 있으면 경계가 없다 — 전역 조회로 넘어가지 않고 존을 비운다."""
    aircon = _aircon(store_id=uuid4(), zone_id=uuid4())
    service, repo, aircons = _zone_service(hub_store_id=None, aircon=aircon, node_aircon_id=aircon.id)

    service.process_report(_report())

    assert len(repo.readings) == 1
    assert repo.readings[0].zone_id is None
    assert aircons.calls == []


def test_zone_lookup_failure_still_stores_the_reading_and_warns(caplog):
    """존 조회가 터져도 리딩은 저장한다 — 귀속을 못 적는 것이 리딩을 잃는 것보다 싸다."""
    store_id = uuid4()
    service, repo, _ = _zone_service(
        hub_store_id=store_id,
        node_aircon_id=uuid4(),
        aircon_repo=FakeAirconRepo(fail=True),
    )

    with caplog.at_level("WARNING"):
        service.process_report(_report())

    assert len(repo.readings) == 1
    assert repo.readings[0].zone_id is None
    assert "sensor_reading_zone_lookup_failed" in _obs_events(caplog)
    assert "sensor_readings_save_failed" not in _obs_events(caplog)


# ────────────────────────────────────────────────────────────────────────────
# 수신 로그의 매장·존 — 알림이 허브 MAC 대신 매장·존으로 거르는 칸
# ────────────────────────────────────────────────────────────────────────────


def test_receive_log_carries_the_hub_store_and_the_zone_as_strings(caplog):
    """수신 로그는 자동등록·존 풀이 뒤에 찍혀 허브의 매장과 노드의 존을 문자열로 싣는다."""
    store_id, zone_id = uuid4(), uuid4()
    aircon = _aircon(store_id=store_id, zone_id=zone_id)
    service, _, _ = _zone_service(hub_store_id=store_id, aircon=aircon, node_aircon_id=aircon.id)

    with caplog.at_level("INFO"):
        service.process_report(_report())

    payload = _payload(caplog)
    assert payload["store_id"] == str(store_id)
    assert payload["zone_id"] == str(zone_id)


def test_receive_log_leaves_the_zone_null_for_an_unpaired_node(caplog):
    """매장은 알아도 존을 모르면 존만 null 이다 — 칸은 빠지지 않는다."""
    store_id = uuid4()
    service, _, _ = _zone_service(hub_store_id=store_id)

    with caplog.at_level("INFO"):
        service.process_report(_report())

    payload = _payload(caplog)
    assert payload["store_id"] == str(store_id)
    assert payload["zone_id"] is None


def test_receive_log_leaves_both_null_for_a_hub_without_a_store(caplog):
    aircon = _aircon(store_id=uuid4(), zone_id=uuid4())
    service, _, _ = _zone_service(hub_store_id=None, aircon=aircon, node_aircon_id=aircon.id)

    with caplog.at_level("INFO"):
        service.process_report(_report())

    payload = _payload(caplog)
    assert payload["store_id"] is None
    assert payload["zone_id"] is None


def test_ir_node_status_log_carries_the_store_and_zone_of_its_aircon(caplog):
    """IR 생존신호는 리딩으로 저장되지 않아도 수신 로그에는 매장·존이 실린다."""
    store_id, zone_id = uuid4(), uuid4()
    aircon = _aircon(store_id=store_id, zone_id=zone_id)
    service, repo, _ = _zone_service(hub_store_id=store_id, aircon=aircon, node_aircon_id=aircon.id)

    with caplog.at_level("INFO"):
        service.process_report(_report(node_type="IR_NODE", temperature=None, humidity=None, lux=None))

    payload = _obs_payload(caplog, "node_status")
    assert payload["store_id"] == str(store_id)
    assert payload["zone_id"] == str(zone_id)
    assert repo.readings == []


def test_hub_rejected_by_the_registry_still_logs_one_line_with_both_null(caplog):
    """허브가 대장 게이트에 걸려도 수신 로그는 정확히 한 줄이고 매장·존은 null 이다."""
    service = ReportService(
        telemetry_repository=FakeRepo(),
        device_assignment=FakeRegistration(_node(uuid4()), fail=True, hub=_hub(store_id=uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    with caplog.at_level("INFO"):
        service.process_report(_report())

    payload = _payload(caplog)  # 한 줄이 아니면 여기서 실패한다
    assert payload["hub_id"] == "AA:BB:CC:DD:EE:01"
    assert payload["store_id"] is None
    assert payload["zone_id"] is None


def test_node_rejected_after_the_hub_passed_still_logs_one_line_with_both_null(caplog):
    """허브는 지났는데 노드가 거부되면 받아들인 보고가 아니다 — 허브 매장도 싣지 않는다."""

    class _NodeRejectingRegistration:
        def upsert_hub_and_node(self, hub_mac, node_mac, node_type, *, now):
            raise AppException(DeviceErrorCode.DEVICE_NOT_REGISTERED)

    service = ReportService(
        telemetry_repository=FakeRepo(),
        device_assignment=_NodeRejectingRegistration(),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=RecordingUnitOfWork(),
    )

    for report in (_report(), _report(node_type="IR_NODE", temperature=None, humidity=None, lux=None)):
        caplog.clear()
        with caplog.at_level("INFO"):
            service.process_report(report)

        payload = _payload(caplog)
        assert payload["store_id"] is None
        assert payload["zone_id"] is None


# ────────────────────────────────────────────────────────────────────────────
# 보고 1건 = 트랜잭션 1개
# ────────────────────────────────────────────────────────────────────────────


class _InsideCheck:
    """감싼 대역의 메서드가 불릴 때 경계가 열려 있었는지 적는다."""

    def __init__(self, inner, uow: RecordingUnitOfWork, seen: list):
        self._inner = inner
        self._uow = uow
        self._seen = seen

    def __getattr__(self, attr):
        target = getattr(self._inner, attr)

        def _call(*args, **kwargs):
            self._seen.append((attr, self._uow.is_open))
            return target(*args, **kwargs)

        return _call


def test_a_report_registers_looks_up_and_stores_inside_one_unit_of_work():
    """자동등록 · 존 풀이 · 리딩 저장이 경계 하나 안에서 돈다 — 보고 1건에 트랜잭션 1개."""
    store_id, zone_id = uuid4(), uuid4()
    aircon = _aircon(store_id=store_id, zone_id=zone_id)
    uow = RecordingUnitOfWork()
    seen: list = []
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=_InsideCheck(repo, uow, seen),
        device_assignment=_InsideCheck(
            FakeRegistration(_node(uuid4(), aircon_id=aircon.id), hub=_hub(store_id=store_id)), uow, seen
        ),
        aircon_repository=_InsideCheck(FakeAirconRepo(aircon), uow, seen),
        unit_of_work=uow,
    )

    service.process_report(_report())

    assert uow.entered == 1
    assert uow.exits == [None]
    assert seen == [("upsert_hub_and_node", True), ("find", True), ("create", True)]
    assert repo.readings[0].zone_id == zone_id


def test_a_failed_reading_write_reaches_the_boundary_and_is_still_swallowed(caplog):
    """리딩 저장이 실패하면 그 예외가 경계까지 올라가 같은 보고의 허브 · 노드 갱신까지 되감긴다.

    파이프라인은 지금처럼 안 죽고, 실패는 `sensor_readings_save_failed` 로 남는다.
    """

    class _FailingRepo:
        def create(self, reading):
            raise RuntimeError("insert failed")

    uow = RecordingUnitOfWork()
    service = ReportService(
        telemetry_repository=_FailingRepo(),
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=uow,
    )

    with caplog.at_level("INFO"):
        service.process_report(_report())  # 죽지 않아야 한다

    assert uow.exits == [RuntimeError]
    assert "sensor_readings_save_failed" in _obs_events(caplog)
    assert _payload(caplog)["node_id"] == "AA:BB:CC:DD:EE:11"


def test_a_rejected_registration_does_not_roll_back_the_boundary(caplog):
    """대장 거부 · 소속 충돌은 고장이 아니라 판정이다 — 경계는 정상으로 닫혀 허브 갱신이 남는다."""
    uow = RecordingUnitOfWork()
    service = ReportService(
        telemetry_repository=FakeRepo(),
        device_assignment=FakeRegistration(_node(uuid4()), fail=True),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=uow,
    )

    with caplog.at_level("INFO"):
        service.process_report(_report())

    assert uow.exits == [None]


def test_an_invalid_reading_value_does_not_roll_back_the_boundary(caplog):
    """범위 밖 습도처럼 엔티티가 거부한 값은 DB 실패가 아니다 — 리딩만 건너뛰고 허브 · 노드 갱신은 남는다."""
    uow = RecordingUnitOfWork()
    repo = FakeRepo()
    service = ReportService(
        telemetry_repository=repo,
        device_assignment=FakeRegistration(_node(uuid4())),
        aircon_repository=FakeAirconRepo(),
        unit_of_work=uow,
    )

    with caplog.at_level("INFO"):
        service.process_report(_report(humidity=150.0))

    assert uow.exits == [None]
    assert repo.readings == []
    assert "sensor_readings_save_failed" in _obs_events(caplog)
