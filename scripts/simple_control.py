#!/usr/bin/env python3
"""간단 규칙 제어 (독립 스크립트) — 본죽&비빔밥 안양성원점.

그린고래 간단 제어 MVP v0.6 구현. 서버 자동제어(decide W행렬/probe)는
TEMPIO_CONTROL_STORE_ALLOWLIST에서 이 매장 제외로 비활성화하고, 이 스크립트가 대체.
서버·허브와 동일 MQTT 브로커로 통신하며, IR payload는 앱의 Command.build_ir_command를
재사용해 펌웨어 계약을 보장한다.

실행:  python3 scripts/simple_control.py           # 실제(MQTT)
       python3 scripts/simple_control.py test      # 요일별 시뮬(로직 검증, MQTT 없음)

※ main 머지=자동배포(CI)지만 이 스크립트는 standalone — 배포돼도 스스로 실행되지 않는다.
  EC2에서 수동 실행(systemd 권장). 실행 전 TEMPIO_CONTROL_STORE_ALLOWLIST에서
  이 매장 제외 필수(서버 자동제어와 충돌 방지).
"""
import json
import os
import sys
import time as _time
from datetime import datetime, time as dtime, timedelta, date
from pathlib import Path
from zoneinfo import ZoneInfo

# 앱의 IR 명령 빌더 재사용 (펌웨어 payload 계약 보장) — repo 루트를 path에 추가
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app.core.ports.models.device import Command  # noqa: E402

KST = ZoneInfo("Asia/Seoul")

# ══════════════════════════════════════════════════════════════════════
# 매장 설정 — 본죽&비빔밥 안양성원점 (euns 2026-07-10 coreDB 15.164.32.197)
# ══════════════════════════════════════════════════════════════════════
STORE_ID    = "019f4806"                 # 서버 allowlist에서 제외할 store id
HUB_TOPIC   = "14c19fc6a238"             # hub MAC 14:C1:9F:C6:A2:38 → 토픽 형식
BROKER_HOST = os.environ.get("SIMPLE_CONTROL_BROKER_HOST", "localhost")   # compose에선 mosquitto
BROKER_PORT = int(os.environ.get("SIMPLE_CONTROL_BROKER_PORT", "1883"))

# 존별: 자기 센서(node_id)로 자기 AC(IR target) 독립 제어
ZONES = {
    "K": {  # 주방
        "sensor_node": "44:b1:76:19:a4:a6",
        "ir_target":   "44:b1:76:18:3b:7a",   # 실측 확정 — 매장 MQTT report에서 type=ir로 직접 확인 (2026-07-11)
        "open_setpoint": 23,                   # 영업중 목표
    },
    "H": {  # 홀
        "sensor_node": "44:b1:76:17:0d:2a",
        "ir_target":   "9c:cc:01:67:96:e6",
        "open_setpoint": 23,                   # 팀 결정 2026-07-11
    },
}

# ── 영업 스케줄 (holiday·요일) ──────────────────────────────────────────
WEEKLY_HOURS = {                              # weekday(): 월=0…일=6, None=휴무
    0: (dtime(7, 0), dtime(20, 0)),  1: (dtime(7, 0), dtime(20, 0)),
    2: (dtime(7, 0), dtime(20, 0)),  3: (dtime(7, 0), dtime(20, 0)),
    4: (dtime(7, 0), dtime(20, 0)),  5: (dtime(10, 0), dtime(20, 0)),
    6: None,
}
BREAK_START, BREAK_END = dtime(14, 30), dtime(16, 0)
HOLIDAY_HOURS = {date(2026, 7, 17): (dtime(10, 0), dtime(20, 0))}   # 제헌절

# ── 파라미터 (deadband 1℃) ─────────────────────────────────────────────
DEADBAND       = 1.0
PRE_OPEN_LEAD  = timedelta(minutes=10)
PRE_CLOSE_LEAD = timedelta(minutes=30)
MIN_INTERVAL   = timedelta(minutes=15)
DRY_MINUTES    = timedelta(minutes=30)        # 끄기 전 송풍(드라이-오프)
STALE          = timedelta(minutes=10)        # 센서 리딩 만료
POLL_SECONDS   = 60
# 주방 CLOSED 과열 FSM
K_HOT, K_COOL_DONE, K_TARGET = 28.0, 25.0, 22
K_VENT = timedelta(minutes=30)


def store_hours(d):
    return HOLIDAY_HOURS.get(d, WEEKLY_HOURS[d.weekday()])


# ══════════════════════════════════════════════════════════════════════
# 상태 + 명령 가드
# ══════════════════════════════════════════════════════════════════════
_state = {}   # zone -> {"mode","setpoint","fan","since"}
_last  = {}   # zone -> datetime (마지막 발행)
_kfsm  = {"phase": "IDLE", "vent_since": None}   # 주방 CLOSED FSM


def _emit(zone, power, mode, temp, fan, now, *, force=False, reassert=None):
    """명령 발행(중복 skip + 15분 가드). force=스케줄전환·드라이오프·FSM(항상 통과).

    reassert: 같은 목표 상태라도 마지막 발행 후 이 시간이 지나면 재전송(QoS0/IR 유실 대비).
    안전 크리티컬(야간 주방 COOL)에만 사용 — 영업 중엔 미사용(불필요한 비프음 방지).
    재전송은 sent_at만 갱신하고 since(상태 진입 시각)는 유지한다(드라이오프 타이머 보존).
    """
    target = (power, mode, temp, fan)
    cur = _state.get(zone)
    if cur and (cur["power"], cur["mode"], cur["setpoint"], cur["fan"]) == target:
        if reassert is None or now - cur["sent_at"] < reassert:
            return
        cmd = Command.build_ir_command(
            target=ZONES[zone]["ir_target"], power=power,
            mode=mode, temp=temp, fan=fan,
        )
        _publish(cmd)                                    # 재전송 (멱등)
        cur["sent_at"] = now
        _last[zone] = now
        return
    if not force and zone in _last and now - _last[zone] < MIN_INTERVAL:
        return
    cmd = Command.build_ir_command(
        target=ZONES[zone]["ir_target"], power=power,
        mode=mode, temp=temp, fan=fan,
    )
    _publish(cmd)
    _state[zone] = {"power": power, "mode": mode, "setpoint": temp, "fan": fan,
                    "since": now, "sent_at": now}
    _last[zone] = now


def _want_off(zone, now):
    """드라이-오프: COOL 직후 바로 OFF 금지 → FAN 30분 거쳐 OFF."""
    cur = _state.get(zone)
    if cur and cur["power"] and cur["mode"] == "COOL":
        _emit(zone, True, "FAN", None, "MEDIUM", now, force=True)   # 먼저 송풍
        return
    if cur and cur["power"] and cur["mode"] == "FAN":
        if now - cur["since"] < DRY_MINUTES:                        # 아직 건조중
            return
    _emit(zone, False, None, None, None, now, force=True)           # OFF (멱등)


# ══════════════════════════════════════════════════════════════════════
# Phase 판정
# ══════════════════════════════════════════════════════════════════════
def phase_of(now):
    hours = store_hours(now.date())
    if hours is None:
        return "CLOSED", None, None
    o, c = hours
    open_dt  = datetime.combine(now.date(), o, tzinfo=KST)
    close_dt = datetime.combine(now.date(), c, tzinfo=KST)
    if now < open_dt - PRE_OPEN_LEAD or now >= close_dt:
        return "CLOSED", open_dt, close_dt
    if now < open_dt:
        return "PRE_OPEN", open_dt, close_dt
    if now >= close_dt - PRE_CLOSE_LEAD:
        return "PRE_CLOSE", open_dt, close_dt
    return "OPEN", open_dt, close_dt


def break_state(now):
    """브레이크타임 구간 판정: 'BREAK'(송풍) / 'PRE_REOPEN'(재오픈 예열) / None."""
    if now.date() in HOLIDAY_HOURS:          # 공휴일은 브레이크 없음 (공지 기준)
        return None
    bs = datetime.combine(now.date(), BREAK_START, tzinfo=KST)
    be = datetime.combine(now.date(), BREAK_END, tzinfo=KST)
    if bs <= now < be - PRE_OPEN_LEAD:
        return "BREAK"
    if be - PRE_OPEN_LEAD <= now < be:       # 재오픈 10분 전 냉방 복귀
        return "PRE_REOPEN"
    return None


# ══════════════════════════════════════════════════════════════════════
# 존 제어
# ══════════════════════════════════════════════════════════════════════
def control_zone(zone, now, phase):
    T = read_temp(zone, now)
    S = ZONES[zone]["open_setpoint"]

    if phase == "PRE_OPEN":
        _emit(zone, True, "COOL", S, "MEDIUM", now, force=True)
    elif phase == "PRE_CLOSE":
        _emit(zone, True, "FAN", None, "MEDIUM", now, force=True)   # 마감 전 송풍
    elif phase == "OPEN":
        brk = break_state(now)
        if brk == "BREAK":
            _emit(zone, True, "FAN", None, "MEDIUM", now, force=True)
            return
        if brk == "PRE_REOPEN":              # 재오픈 10분 전 냉방 복귀 (스펙 §4)
            _emit(zone, True, "COOL", S, "MEDIUM", now, force=True)
            return
        if _state.get(zone) is None:         # 콜드스타트(재시작) → COOL(S) 1회, 쾌적 안전 기본
            _emit(zone, True, "COOL", S, "MEDIUM", now, force=True)
            return
        if T is None:                        # 센서 없음/stale → 관망
            return
        if T >= S + DEADBAND:
            _emit(zone, True, "COOL", S, "MEDIUM", now)
        elif T <= S - DEADBAND:
            _emit(zone, True, "FAN", None, "MEDIUM", now)
        # 사이는 관망
    elif phase == "CLOSED":
        if zone == "K":
            control_kitchen_closed(now, T)
        else:
            _want_off(zone, now)             # 홀: 드라이-오프 후 OFF


def control_kitchen_closed(now, T):
    """마감 후 주방 과열 감시 FSM (28℃↑→22℃ 강 → 25℃↓→송풍 → 30분→OFF)."""
    p = _kfsm["phase"]
    if T is None:                            # 센서 없으면 관망(안전: 무행동)
        return
    if T >= K_HOT:                           # 재과열은 어느 상태서든 냉각
        # reassert: 야간 COOL 명령이 유실돼도(QoS0/IR) T≥28 지속 시 30분마다 재전송 — 야채 보호
        _emit("K", True, "COOL", K_TARGET, "HIGH", now, force=True, reassert=timedelta(minutes=30))
        _kfsm["phase"], _kfsm["vent_since"] = "COOLING", None
    elif p == "COOLING" and T <= K_COOL_DONE:
        _emit("K", True, "FAN", None, "HIGH", now, force=True)      # 송풍(냉각완료)
        _kfsm["phase"], _kfsm["vent_since"] = "VENTING", now
    elif p == "VENTING" and _kfsm["vent_since"] and now - _kfsm["vent_since"] >= K_VENT:
        _want_off("K", now)                  # 30분 벤팅 후 OFF(이미 FAN → 멱등)
        _kfsm["phase"], _kfsm["vent_since"] = "IDLE", None
    elif p == "IDLE":
        _want_off("K", now)                  # 평상시 OFF 유지(드라이-오프 멱등)


def tick(now):
    phase, _, _ = phase_of(now)
    for zone in ("K", "H"):
        try:
            control_zone(zone, now, phase)
        except Exception as e:               # 존 단위 격리 — 하나 실패해도 계속
            print(f"[WARN] zone {zone} 실패: {e}")


# ══════════════════════════════════════════════════════════════════════
# MQTT I/O  (report 구독 → 온도 캐시 / commands 발행)
# ══════════════════════════════════════════════════════════════════════
_temps = {}   # node_id(lower) -> (temp, ts)
_mqtt = None


def read_temp(zone, now):
    node = ZONES[zone]["sensor_node"].lower()
    rec = _temps.get(node)
    if rec is None:
        return None
    temp, ts = rec
    if now - ts > STALE:                      # stale → 관망
        return None
    return temp


_cmd_seq = 0


def _publish(cmd):
    global _cmd_seq
    _cmd_seq = (_cmd_seq % 65535) + 1        # 고유 순환 cmd_id (허브 ACK/중복제거용)
    cmd.cmd_id = _cmd_seq
    payload = json.dumps({"commands": [cmd.model_dump()]}, default=str)
    topic = f"tempio/{HUB_TOPIC}/commands"
    if _mqtt is None:
        print(f"[{_now():%H:%M}] PUB {topic}  {payload}")   # 시뮬
    else:
        _mqtt.publish(topic, payload, qos=1)   # 브로커까지 전달 보장(재연결 순간 유실 방지)
        print(f"[{_now():%H:%M}] PUB {topic}  {cmd.payload}")


def _on_message(client, userdata, msg):
    try:
        data = json.loads(msg.payload)
        node = str(data.get("node_id", "")).lower()
        temp = data.get("temperature")
        if node and temp is not None:
            _temps[node] = (float(temp), datetime.now(KST))
    except Exception:
        pass


def _now():
    return _CLOCK if _CLOCK is not None else datetime.now(KST)


_CLOCK = None


def main():
    global _mqtt
    import paho.mqtt.client as mqtt
    try:                                      # paho 2.x / 1.x 호환
        _mqtt = mqtt.Client(mqtt.CallbackAPIVersion.VERSION1)
    except AttributeError:
        _mqtt = mqtt.Client()
    _mqtt.on_message = _on_message
    _mqtt.connect(BROKER_HOST, BROKER_PORT, keepalive=60)
    _mqtt.subscribe("tempio/+/report", qos=0)
    _mqtt.loop_start()
    print(f"간단 제어 시작 — store={STORE_ID} hub={HUB_TOPIC} (Ctrl+C 종료)")
    try:
        while True:
            tick(datetime.now(KST))
            _time.sleep(POLL_SECONDS)
    finally:
        _mqtt.loop_stop()


# ── 시뮬(로직 검증, MQTT 없음) ──────────────────────────────────────────
def simulate_day(d, label, temps):
    global _CLOCK
    _state.clear(); _last.clear()
    _kfsm.update(phase="IDLE", vent_since=None)
    _temps.clear()
    dow = ["월", "화", "수", "목", "금", "토", "일"][d.weekday()]
    print(f"\n===== {label}: {d} ({dow}) =====")
    for m in range(0, 24 * 60, 10):
        _CLOCK = datetime.combine(d, dtime(0, 0), tzinfo=KST) + timedelta(minutes=m)
        for z in ("K", "H"):                  # 시뮬 온도 주입
            _temps[ZONES[z]["sensor_node"].lower()] = (temps[z](m), _CLOCK)
        tick(_CLOCK)
    _CLOCK = None


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "test":
        # 홀=영업중 26→식음, 주방=마감후 29(과열)로 FSM 발동 시나리오
        hall = lambda m: 26.0 - 0.005 * max(0, m - 600)
        kitchen = lambda m: 29.0 if m >= 1200 else 23.0
        simulate_day(date(2026, 7, 13), "평일", {"K": kitchen, "H": hall})
        simulate_day(date(2026, 7, 11), "토요일", {"K": kitchen, "H": hall})
        simulate_day(date(2026, 7, 12), "일요일(휴무)", {"K": kitchen, "H": hall})
    else:
        main()
