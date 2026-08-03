"""ports · Contract — 허브로 내보내는 명령의 발행 계약(Command·CommandEnvelope).

명령 발행 포트가 받는 입력 형태를 규정한다. Command는 에어컨으로 나갈 단일 명령이고
CommandEnvelope는 허브 단위 전송 묶음이다. build_ir_command 팩토리에 펌웨어 IR 계약
(payload의 bool/uint 타입, temp clamp, mode/fan 매핑)을 고정해, 자동·수동 두 호출부가
문자열 dict를 손으로 조립하지 못하게 막는다. 실제 전송·재시도·ACK 추적은 어댑터 몫이다.

- payload 타입은 펌웨어와의 약속이다: power/swing은 JSON bool, mode/fan은 uint,
  temp는 16~30 정수. 값이 바뀌면 여기와 펌웨어(protocol.h)를 동시에 고쳐야 한다.
- IR 명령을 만들 땐 반드시 build_ir_command를 경유한다 — 직접 payload를 짜면
  문자열 "ON"이 펌웨어에서 falsy로 읽혀 명령이 통째로 씹힌다(TG-140).

NOTICE **무엇이 유효한 IR 명령인지도 여기가 진다**(2026-08-04). 전에는 수동 제어 usecase 가
같은 허용 목록을 손으로 한 벌 더 들고 있었고, 그 주석이 스스로 *"한쪽만 늘리면 여기서 통과한
값이 거기서 KeyError 로 500 이 된다"* 고 적어 뒀다. 목록의 정본은 아래 매핑이므로 검증도
같은 자리에 둔다 — 자동·수동 두 호출부가 함께 덮인다.
"""

from typing import ClassVar

from pydantic import BaseModel

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.control import MAX_SAFE_TARGET_TEMP_C, MIN_SAFE_TARGET_TEMP_C


class Command(BaseModel):
    target: str
    type: str
    payload: dict = {}
    cmd_id: int = 0

    # ── TG-140: IR 명령 페이로드 팩토리 ───────────────────────────────────────
    # 왜 존재하나: 예전엔 자동·수동 두 경로가 각자 {"power":"ON","mode":"COOL"}처럼
    # 문자열 dict를 손으로 조립했다. 하지만 펌웨어(IrSend)는 doc["power"]|false로 JSON
    # bool을, mode/fan은 uint(정수)를 기대한다. 문자열 "ON"은 bool이 아니라 falsy로
    # 취급돼 실펌웨어에서 모든 명령이 OFF로 씹혔다. 매핑을 이 팩토리 한 곳에만 모아
    # 계약(bool/uint)을 고정하고, 자동·수동 두 호출부가 반드시 이걸 경유하게 한다.

    # mode 문자열 → 펌웨어 uint 계약 (protocol.h:96). 값 바뀌면 여기 + 펌웨어 동시 수정.
    _IR_MODE_MAP: ClassVar[dict[str, int]] = {
        "AUTO": 0,  # 자동
        "COOL": 1,  # 냉방
        "HEAT": 2,  # 난방
        "DRY": 3,  # 제습
        "FAN": 4,  # 송풍
    }
    # fan 문자열 → 펌웨어 uint 계약 (protocol.h:97). 값 바뀌면 여기 + 펌웨어 동시 수정.
    # 키는 수동 usecase ALLOWED_FAN의 실제 값("MEDIUM")과 일치시킨다(오타/불일치 방지).
    _IR_FAN_MAP: ClassVar[dict[str, int]] = {
        "AUTO": 0,  # 자동
        "LOW": 1,  # 약풍
        "MEDIUM": 2,  # 중풍
        "HIGH": 3,  # 강풍
    }
    # power/swing 이 받는 말. `_coerce_bool` 이 `"ON"` 아닌 것을 전부 거짓으로 접으므로,
    # 이 목록이 없으면 오타 하나가 **조용히 전원 끄기**가 된다.
    _IR_SWITCH_VALUES: ClassVar[frozenset[str]] = frozenset({"ON", "OFF"})
    # 펌웨어 temp 는 uint 16~30 (protocol.h:95). 그 범위의 정본은 도메인의 물리 안전 한계이고
    # 여기서는 그것을 정수 격자로 옮겨 쓴다 — 두 곳에 숫자를 적으면 한쪽만 바뀌는 날이 온다.
    _IR_TEMP_MIN: ClassVar[int] = int(MIN_SAFE_TARGET_TEMP_C)
    _IR_TEMP_MAX: ClassVar[int] = int(MAX_SAFE_TARGET_TEMP_C)

    @staticmethod
    def _coerce_bool(value) -> bool:
        # 자동 경로는 bool(on/off), 수동 경로는 "ON"/"OFF" 문자열을 준다 → 둘 다 bool로.
        # (TG-140 버그의 핵: 문자열을 그대로 두면 펌웨어에서 falsy=OFF로 씹힘)
        if isinstance(value, str):
            return value.strip().upper() == "ON"
        return bool(value)

    @classmethod
    def build_ir_command(
        cls,
        target: str,
        *,
        power,
        temp=None,
        mode=None,
        fan=None,
        swing=None,
    ) -> "Command":
        """IR 명령(IR_SEND) 1건을 펌웨어 계약대로 만든다. **유효하지 않으면 거절한다.**

        `None` 으로 준 필드는 payload 에서 생략한다(펌웨어에 기본값이 있다: `doc["x"]|default`).
        `power` 만 필수다 — 끄기는 그것 하나로 표현된다.

        NOTICE **조정하지 않고 거절한다.** 전에는 범위 밖 온도를 16~30 으로 clamp 해서,
        35도를 요청하면 30도가 나가는데 아무도 안 알려줬다(2026-08-04 에 걷었다).

        Args:
            target: 명령이 갈 노드 MAC. 허브가 이 값으로 BLE 노드를 찾는다.
            power: `"ON"`·`"OFF"` 또는 bool. 자동 경로는 bool, 수동 경로는 문자열을 준다.
            temp: 목표 온도. 물리 안전 범위 안이어야 하고, IR 격자에 맞춰 정수로 반올림된다.
            mode: 운전 모드. fan: 풍량. swing: `"ON"`·`"OFF"` 또는 bool.
        Returns:
            펌웨어가 읽는 모양의 명령 한 건.
        Raises:
            AppException: 허용 어휘 밖이거나 온도가 범위 밖이면
                `DASHBOARD_INVALID_CONTROL_PAYLOAD`.
        """
        cls._ensure_switch(power)
        cls._ensure_switch(swing)
        cls._ensure_in(mode, cls._IR_MODE_MAP)
        cls._ensure_in(fan, cls._IR_FAN_MAP)
        cls._ensure_temp(temp)

        # power 는 펌웨어가 JSON bool 로 읽는다(`doc["power"]|false`).
        payload: dict = {"power": cls._coerce_bool(power)}
        if mode is not None:
            payload["mode"] = cls._IR_MODE_MAP[mode]  # 문자열 → uint (protocol.h:96)
        if temp is not None:
            # IR 은 1℃ 격자다 — 소수 목표온도를 반올림한다. 범위는 위에서 이미 봤다.
            payload["temp"] = int(round(float(temp)))
        if fan is not None:
            payload["fan"] = cls._IR_FAN_MAP[fan]  # 문자열 → uint (protocol.h:97)
        if swing is not None:
            payload["swing"] = cls._coerce_bool(swing)  # 펌웨어 bool (doc["swing"]|false)
        return cls(target=target, type="IR_SEND", payload=payload)

    @classmethod
    def _ensure_switch(cls, value) -> None:
        """켬/끔 자리에 온 값이 뜻이 통하는가. bool 은 그대로 통과한다(자동 경로가 준다)."""
        if value is None or isinstance(value, bool):
            return
        if not isinstance(value, str) or value.strip().upper() not in cls._IR_SWITCH_VALUES:
            raise AppException(DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)

    @classmethod
    def _ensure_in(cls, value, allowed: dict[str, int]) -> None:
        """어휘 밖이면 거절한다 — 그냥 두면 아래 매핑이 `KeyError` 로 500 을 낸다."""
        if value is not None and value not in allowed:
            raise AppException(DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)

    @classmethod
    def _ensure_temp(cls, temp) -> None:
        """물리 안전 범위 밖이면 거절한다.

        정수 격자(`_IR_TEMP_MIN`~`_IR_TEMP_MAX`)가 아니라 **도메인 한계**로 잰다 —
        `29.6` 은 반올림하면 30 이라 보낼 수 있어야 하고, `30.4` 는 안 된다.
        """
        if temp is None:
            return
        usable = isinstance(temp, (int, float)) and not isinstance(temp, bool)
        if not usable or not (MIN_SAFE_TARGET_TEMP_C <= temp <= MAX_SAFE_TARGET_TEMP_C):
            raise AppException(DeviceErrorCode.DASHBOARD_INVALID_CONTROL_PAYLOAD)


class CommandEnvelope(BaseModel):
    hub_id: str
    commands: list[Command]
