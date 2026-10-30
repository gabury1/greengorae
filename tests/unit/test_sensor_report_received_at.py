"""`SensorReport.from_mqtt_payload` 의 측정 시각 — 수신 시각 · 허브가 보낸 `captured_at`.

허브와 노드는 지금 시각을 보내지 않는다. 그래서 측정 시각의 기준은 수신 워커가 받은 시각이고
(W1), 허브가 NTP 로 맞춘 `captured_at`(UTC epoch 밀리초)을 보내면 기준과 1분 안일 때만
그 값을 쓴다(W12). 판 문서: `2단계 — 저장 워커` ④.
"""

import logging
from datetime import UTC, datetime, timedelta

import pytest

from app.core.ports.contracts.sensor_report import SensorReport

HUB = "9E:1F:00:00:0A:01"
RECEIVED = datetime(2026, 10, 30, 10, 0, 0, 123000, tzinfo=UTC)


def _payload(**fields) -> dict:
    data = {"node_id": "9E:1F:00:00:0A:02", "node_type": "sensor", "temperature": 24.5}
    data.update(fields)
    return data


def _epoch_ms(moment: datetime) -> int:
    return int(moment.timestamp() * 1000)


def _rejections(caplog) -> list[dict]:
    events = []
    for record in caplog.records:
        observed = getattr(record, "_obs", {})
        if observed.get("event") == "sensor_captured_at_rejected":
            events.append(observed)
    return events


def test_received_at_becomes_the_measured_time():
    report = SensorReport.from_mqtt_payload(HUB, _payload(), received_at=RECEIVED)

    assert report.timestamp == RECEIVED


def test_without_received_at_the_server_clock_is_used_as_before():
    before = datetime.now(UTC)
    report = SensorReport.from_mqtt_payload(HUB, _payload())
    after = datetime.now(UTC)

    assert before <= report.timestamp <= after


@pytest.mark.parametrize("offset", [timedelta(seconds=-60), timedelta(seconds=-3), timedelta(seconds=59)])
def test_captured_at_within_a_minute_is_used(offset, caplog):
    captured = RECEIVED + offset

    with caplog.at_level(logging.INFO):
        report = SensorReport.from_mqtt_payload(
            HUB, _payload(captured_at=_epoch_ms(captured)), received_at=RECEIVED
        )

    assert report.timestamp == captured
    assert _rejections(caplog) == []


@pytest.mark.parametrize(
    ("name", "captured_at"),
    [
        ("1분 넘게 과거", _epoch_ms(RECEIVED - timedelta(seconds=61))),
        ("1분 넘게 미래", _epoch_ms(RECEIVED + timedelta(seconds=61))),
        ("음수", -1),
        ("숫자 아님", "10:00:00"),
        ("참거짓", True),
        ("소수", 1793354400123.5),
        # 날짜로 못 바꾸는 크기 — 보고 전체를 버리지 않고 수신 시각으로 간다
        ("아주 큰 수", 10**20),
    ],
    ids=lambda value: value if isinstance(value, str) else None,
)
def test_captured_at_that_cannot_be_trusted_falls_back_to_received_at(name, captured_at, caplog):
    with caplog.at_level(logging.INFO):
        report = SensorReport.from_mqtt_payload(HUB, _payload(captured_at=captured_at), received_at=RECEIVED)

    assert report.timestamp == RECEIVED
    rejections = _rejections(caplog)
    assert len(rejections) == 1
    assert rejections[0]["payload"]["hub_id"] == HUB
    assert rejections[0]["payload"]["captured_at"] == captured_at


def test_captured_at_is_not_kept_as_a_field():
    report = SensorReport.from_mqtt_payload(
        HUB, _payload(captured_at=_epoch_ms(RECEIVED)), received_at=RECEIVED
    )

    assert "captured_at" not in report.model_dump()
