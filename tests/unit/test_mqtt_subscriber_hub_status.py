"""hub_status 기반 허브 liveness 추적 — MqttSubscriber 콜백 위임 단위 테스트.

펌웨어가 5분 주기 heartbeat로 tempio/<hub_id>/report에
{"type":"hub_status", ...}를 발행한다. subscriber는 이 메시지를 받으면
on_report/on_ack와 같은 패턴으로 hub_status 콜백(container가 꽂아준
허브 last_seen 갱신 로직)에 canonical hub_id를 넘겨 위임해야 한다.

실제 MQTT 연결 없이 메시지 1건 처리 경계(_handle_message)에서 검증한다.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber


def _message(topic: str, payload: dict | bytes) -> SimpleNamespace:
    """aiomqtt 메시지 대역 — subscriber는 .topic과 .payload만 사용한다."""
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return SimpleNamespace(topic=topic, payload=raw)


def _hub_status_payload(**overrides) -> dict:
    """펌웨어 heartbeat 계약 payload (hub_command.cpp handleHubStatus)."""
    payload = {
        "type": "hub_status",
        "ble_connected": 2,  # 펌웨어는 bleConnectedCount() 정수 전송
        "pending_slots": 2,
        "pending_commands": 1,
        "free_heap": 123456,
        "uptime_ms": 987654,
        "mqtt_connected": True,
        "wifi_rssi": -55,
    }
    payload.update(overrides)
    return payload


@pytest.mark.asyncio
async def test_hub_status_delegates_to_hub_status_callback():
    """hub_status 수신 시 등록된 콜백이 canonical hub_id로 호출된다."""
    sub = MqttSubscriber()
    received: list[str] = []
    sub.on_hub_status(received.append)

    msg = _message("tempio/aabbccddee01/report", _hub_status_payload())
    await sub._handle_message(msg)

    assert received == ["AA:BB:CC:DD:EE:01"]


@pytest.mark.asyncio
async def test_hub_status_does_not_invoke_report_or_ack_callbacks():
    """hub_status는 센서 리포트/ACK 경로로 흘러들면 안 된다."""
    sub = MqttSubscriber()
    report_calls: list = []
    ack_calls: list = []
    sub.on_report(report_calls.append)
    sub.on_ack(lambda *args: ack_calls.append(args))
    sub.on_hub_status(lambda hub_id: None)

    msg = _message("tempio/aabbccddee01/report", _hub_status_payload())
    await sub._handle_message(msg)

    assert report_calls == []
    assert ack_calls == []


@pytest.mark.asyncio
async def test_hub_status_without_callback_does_not_raise():
    """콜백 미등록 상태(조립 전)에서도 hub_status 수신이 터지지 않는다."""
    sub = MqttSubscriber()

    msg = _message("tempio/aabbccddee01/report", _hub_status_payload())
    await sub._handle_message(msg)  # 예외 없으면 통과


@pytest.mark.asyncio
async def test_hub_status_callback_error_is_absorbed(caplog):
    """콜백(DB 갱신) 실패가 메시지 루프를 죽이면 안 된다 — 예외 흡수.

    흡수하되 silent drop은 아니어야 한다: mqtt_message_error 이벤트가
    실패 지점 라벨(callback=on_hub_status)과 함께 ERROR로 남는지 검증.
    """
    sub = MqttSubscriber()

    def _boom(hub_id: str) -> None:
        raise RuntimeError("db down")

    sub.on_hub_status(_boom)

    msg = _message("tempio/aabbccddee01/report", _hub_status_payload())
    with caplog.at_level("ERROR", logger="app.core.adapters.inbound.mqtt_subscriber"):
        await sub._handle_message(msg)  # 예외 없으면 통과

    error_records = [
        r
        for r in caplog.records
        if getattr(
            r,
            "_obs",
            {},
        ).get("event")
        == "mqtt_message_error"
    ]
    assert len(error_records) == 1
    # 실패 지점이 on_report로 오라벨되지 않고 실제 분기명으로 남는다.
    assert error_records[0]._obs["payload"]["callback"] == "on_hub_status"


@pytest.mark.asyncio
async def test_cmd_ack_still_delegates_to_ack_callback():
    """(회귀 가드) cmd_ack 위임 경로가 기존대로 동작한다."""
    sub = MqttSubscriber()
    ack_calls: list = []
    sub.on_ack(lambda hub_id, cmd_id, success: ack_calls.append((hub_id, cmd_id, success)))

    msg = _message(
        "tempio/aabbccddee01/report",
        {"type": "cmd_ack", "cmd_id": 7, "success": True},
    )
    await sub._handle_message(msg)

    assert ack_calls == [("AA:BB:CC:DD:EE:01", 7, True)]


@pytest.mark.asyncio
async def test_sensor_report_still_delegates_to_report_callback():
    """(회귀 가드) 센서 리포트 위임 경로가 기존대로 동작한다."""
    sub = MqttSubscriber()
    reports: list = []
    sub.on_report(reports.append)

    msg = _message(
        "tempio/aabbccddee01/report",
        {"node_id": "aa:bb:cc:dd:ee:11", "node_type": "sensor", "temperature": 25.0},
    )
    await sub._handle_message(msg)

    assert len(reports) == 1
    assert reports[0].hub_id == "AA:BB:CC:DD:EE:01"
    assert reports[0].node_id == "AA:BB:CC:DD:EE:11"


@pytest.mark.asyncio
async def test_firmware_hub_id_normalized_via_report_callback():
    """토픽의 펌웨어 형식 hub_id('aabbccddee01')가 콜백에 도달한 SensorReport에서는
    canonical('AA:BB:CC:DD:EE:01')이어야 한다 — _handle_message를 실제로 태워 확인한다.
    """
    sub = MqttSubscriber()
    reports: list = []
    sub.on_report(reports.append)

    msg = _message(
        "tempio/aabbccddee01/report",
        {"node_id": "AA:BB:CC:DD:EE:11", "node_type": "sensor", "temperature": 25.0},
    )
    await sub._handle_message(msg)

    assert reports[0].hub_id == "AA:BB:CC:DD:EE:01"


@pytest.mark.asyncio
async def test_firmware_node_id_normalized_via_report_callback():
    """payload의 펌웨어 형식 node_id('aa:bb:cc:dd:ee:12')가 콜백에 도달한 SensorReport에서는
    canonical('AA:BB:CC:DD:EE:12')이어야 한다 — _handle_message를 실제로 태워 확인한다.
    """
    sub = MqttSubscriber()
    reports: list = []
    sub.on_report(reports.append)

    msg = _message(
        "tempio/aabbccddee01/report",
        {"node_id": "aa:bb:cc:dd:ee:12", "node_type": "sensor", "temperature": 25.0},
    )
    await sub._handle_message(msg)

    assert reports[0].node_id == "AA:BB:CC:DD:EE:12"


@pytest.mark.asyncio
async def test_malformed_json_does_not_raise():
    """깨진 payload는 ERROR 로그로 흡수되고 루프는 계속된다."""
    sub = MqttSubscriber()
    sub.on_hub_status(lambda hub_id: None)

    msg = _message("tempio/aabbccddee01/report", b"{not json")
    await sub._handle_message(msg)  # 예외 없으면 통과


@pytest.mark.asyncio
async def test_invalid_topic_is_ignored():
    """세그먼트 3개가 아닌 토픽은 무시한다 (콜백 미호출)."""
    sub = MqttSubscriber()
    received: list[str] = []
    sub.on_hub_status(received.append)

    msg = _message("tempio/report", _hub_status_payload())
    await sub._handle_message(msg)

    assert received == []
