"""domain · Enum — 장치 명령 종류."""

from enum import StrEnum


class CommandType(StrEnum):
    IR_SEND = "IR_SEND"  # 에어컨으로 IR 명령 발사 — 타겟: 에어컨
    IR_TIMING = "IR_TIMING"  # IR 타이밍 조정 — 타겟: 에어컨
    SET_INTERVAL = "SET_INTERVAL"  # 노드 리포트 주기 변경 — 타겟: 노드
    RESET_NODE = "RESET_NODE"  # 노드 재시작 — 타겟: 노드
    TEST = "TEST"  # 노드 점검용 — 타겟: 노드
    HUB_STATUS = "HUB_STATUS"  # 허브 상태 조회 — 타겟: 허브
    SET_PROTOCOL = "SET_PROTOCOL"  # 노드 IR 프로토콜 변경 — 타겟: 노드
    RESET_HUB = "RESET_HUB"  # 허브 재시작 — 타겟: 허브
