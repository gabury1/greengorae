"""hub_status 에 붙는 `whitelist` 객체 — MqttSubscriber 콜백 위임 단위 테스트 (F1).

허브가 화이트리스트 설정 응답·관측이 바뀔 때만 `hub_status` 에 `whitelist` 객체를 함께
보낸다(5분 하트비트에는 없음). 이 어댑터는 **판정도 재발행도 하지 않는다** — 기존
로그·생존 콜백을 그대로 먼저 부른 뒤, `whitelist` 가 dict 면 별도 콜백
(`on_hub_whitelist_report`)에 원문을 그대로 넘길 뿐이다(허브 화이트리스트 설계 §3 D5·
§8.2).
"""

from __future__ import annotations

import json
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.core.adapters.inbound.mqtt_subscriber import MqttSubscriber


def _message(topic: str, payload: dict | bytes) -> SimpleNamespace:
    raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
    return SimpleNamespace(topic=topic, payload=raw)


def _hub_status_payload(**overrides) -> dict:
    payload = {
        "type": "hub_status",
        "ble_connected": 2,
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
async def test_a_whitelist_object_reaches_both_the_liveness_and_the_report_callback():
    """기존 생존 콜백을 그대로 부른 뒤 기록 콜백도 부른다 — 원문 그대로 넘긴다."""
    sub = MqttSubscriber()
    liveness_calls: list[str] = []
    report_calls: list[tuple] = []
    sub.on_hub_status(liveness_calls.append)
    sub.on_hub_whitelist_report(lambda hub_id, report, now: report_calls.append((hub_id, report, now)))
    whitelist = {"phase": "applied_saved", "capacity": 12, "applied_addresses": ["44:b1:76:17:0d:2a"]}

    msg = _message("tempio/aabbccddee01/report", _hub_status_payload(whitelist=whitelist))
    await sub._handle_message(msg)

    assert liveness_calls == ["AA:BB:CC:DD:EE:01"]
    assert len(report_calls) == 1
    hub_id, report, now = report_calls[0]
    assert hub_id == "AA:BB:CC:DD:EE:01"
    assert report == whitelist  # 원문 그대로 — 손을 안 댄다
    assert isinstance(now, datetime)


@pytest.mark.asyncio
async def test_a_heartbeat_without_whitelist_does_not_call_the_report_callback():
    """하트비트(설정 변화 없음)에는 `whitelist` 가 없다 — 기록 콜백 0회."""
    sub = MqttSubscriber()
    report_calls: list = []
    sub.on_hub_whitelist_report(lambda *args: report_calls.append(args))

    msg = _message("tempio/aabbccddee01/report", _hub_status_payload())
    await sub._handle_message(msg)

    assert report_calls == []


@pytest.mark.parametrize(
    "malformed_whitelist",
    [
        pytest.param("applied_saved", id="string"),
        pytest.param(["applied_saved"], id="array"),
        pytest.param(12, id="number"),
        pytest.param(True, id="boolean"),
    ],
)
@pytest.mark.asyncio
async def test_a_non_object_whitelist_is_ignored_with_a_log(caplog, malformed_whitelist):
    sub = MqttSubscriber()
    report_calls: list = []
    sub.on_hub_whitelist_report(lambda *args: report_calls.append(args))

    msg = _message("tempio/aabbccddee01/report", _hub_status_payload(whitelist=malformed_whitelist))
    with caplog.at_level("WARNING", logger="app.core.adapters.inbound.mqtt_subscriber"):
        await sub._handle_message(msg)

    assert report_calls == []
    invalid = [
        r for r in caplog.records if getattr(r, "_obs", {}).get("event") == "hub_whitelist_report_invalid"
    ]
    assert len(invalid) == 1
    assert invalid[0]._obs["payload"]["hub_id"] == "AA:BB:CC:DD:EE:01"


@pytest.mark.parametrize("phase", ["rejected", "busy_commands", "recovery_required", "unknown_phase"])
@pytest.mark.asyncio
async def test_any_phase_is_forwarded_verbatim_without_branching(phase):
    """서버가 phase 로 분기하지 않는다(§3 D5) — 어떤 phase 든 그대로 콜백에 실린다."""
    sub = MqttSubscriber()
    report_calls: list = []
    sub.on_hub_whitelist_report(lambda hub_id, report, now: report_calls.append(report))

    msg = _message("tempio/aabbccddee01/report", _hub_status_payload(whitelist={"phase": phase}))
    await sub._handle_message(msg)

    assert report_calls == [{"phase": phase}]


@pytest.mark.asyncio
async def test_no_callback_registered_does_not_raise():
    """콜백 미등록(조립 전)에서도 whitelist 수신이 안 터진다."""
    sub = MqttSubscriber()
    sub.on_hub_status(lambda hub_id: None)

    msg = _message("tempio/aabbccddee01/report", _hub_status_payload(whitelist={"phase": "applied_saved"}))
    await sub._handle_message(msg)  # 예외 없으면 통과


@pytest.mark.asyncio
async def test_the_report_callback_failure_does_not_break_the_existing_liveness_path(caplog):
    """기록 콜백이 터져도 생존 콜백(이미 끝남)의 효과와 메시지 루프는 안 죽는다."""
    sub = MqttSubscriber()
    liveness_calls: list[str] = []
    sub.on_hub_status(liveness_calls.append)

    def _boom(hub_id, report, now):
        raise RuntimeError("db down")

    sub.on_hub_whitelist_report(_boom)

    msg = _message("tempio/aabbccddee01/report", _hub_status_payload(whitelist={"phase": "applied_saved"}))
    with caplog.at_level("WARNING", logger="app.core.adapters.inbound.mqtt_subscriber"):
        await sub._handle_message(msg)  # 예외 없으면 통과

    assert liveness_calls == ["AA:BB:CC:DD:EE:01"]  # 이미 성공한 효과는 그대로
    failed = [
        r
        for r in caplog.records
        if getattr(r, "_obs", {}).get("event") == "hub_whitelist_report_record_failed"
    ]
    assert len(failed) == 1
