"""domain · Enum — 명령 출처.

장치 명령 한 건이 어디서 나왔는지를 가르는 어휘. `device_commands.source` 컬럼이 담는
값의 정본이다.

- **수동 명령은 지시한 사람이 있어야 한다.** 저장 제약
  (`ck_device_commands_manual_source`)이 `MANUAL` 에 `member_id` 를 요구하고,
  `DeviceCommand.issue` 가 저장 전에 같은 규칙을 건다 — 누가 눌렀는지 모르는 수동 명령은
  감사할 수 없다.
- 저장 제약과 짝이다 — `ck_device_commands_source` 가 같은 목록을 들고 있다.
"""

from enum import StrEnum


class CommandSource(StrEnum):
    AUTO = "AUTO"  # 자동제어 판단에서 나왔다
    MANUAL = "MANUAL"  # 사람이 지시했다 — member_id 가 반드시 있다
    SYSTEM = "SYSTEM"  # 시스템 내부 동작(점검·복구 등)
