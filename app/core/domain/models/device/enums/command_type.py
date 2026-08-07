"""domain · Enum — 장치 명령 종류.

우리가 **기록하는** 명령이 무엇을 시키는 것인지 가르는 어휘. `device_commands.command_type`
컬럼이 담는 값의 정본이다.

**MQTT 로 나가는 `Command.type` 과 다른 어휘다.** 겹쳐 보이지만 변경 이유가 다르다 —
저쪽은 펌웨어와의 약속이라 펌웨어가 바뀌면 바뀌고(`ports/contracts/command.py`), 이쪽은
"무엇을 기록할지"라 우리가 정한다. 실제로 값이 어긋나 있다: MQTT 쪽에는 `SET_PROTOCOL` 이
있는데 여기엔 없고, MQTT 의 `RESET` 은 여기서 `RESET_NODE` 다. 합치면 한쪽이 바뀔 때 다른
쪽이 조용히 끌려간다.

- 종류마다 **필요한 타겟이 다르다.** 그 규칙은 저장 제약 셋
  (`ck_device_commands_ir_target`·`…_node_target`·`…_hub_target`)이 지고 있었고, 이제
  `DeviceCommand.issue` 가 저장 전에 같은 규칙을 건다.
- 저장 제약과 짝이다 — `ck_device_commands_command_type` 이 같은 목록을 들고 있다.
"""

from enum import StrEnum


class CommandType(StrEnum):
    IR_SEND = "IR_SEND"  # 에어컨으로 IR 명령 발사 — 타겟: 에어컨
    IR_TIMING = "IR_TIMING"  # IR 타이밍 조정 — 타겟: 에어컨
    SET_INTERVAL = "SET_INTERVAL"  # 노드 리포트 주기 변경 — 타겟: 노드
    RESET_NODE = "RESET_NODE"  # 노드 재시작 — 타겟: 노드
    TEST = "TEST"  # 노드 점검용 — 타겟: 노드
    HUB_STATUS = "HUB_STATUS"  # 허브 상태 조회 — 타겟: 허브
