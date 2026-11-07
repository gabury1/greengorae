"""domain · Enum — 장치 명령 종류."""

from enum import StrEnum


class CommandType(StrEnum):
    # 값이 곧 펌웨어가 받는 이름이다. 저장 이름과 허브로 나가는 이름을 따로 두지 않는다.
    IR_SEND = "IR_SEND"  # 에어컨으로 IR 명령 발사 — 타겟: 에어컨
    IR_TIMING = "IR_TIMING"  # IR 타이밍 조정 — 타겟: 에어컨
    SET_INTERVAL = "SET_INTERVAL"  # 노드 리포트 주기 변경 — 타겟: 노드
    NODE_RESET = (
        "NODE_RESET"  # 노드 리셋(payload level 0 재부팅 · 1 페어링 삭제 · 2 공장 초기화) — 타겟: 노드
    )
    TEST = "TEST"  # 노드 점검용 — 타겟: 노드
    HUB_STATUS = "HUB_STATUS"  # 허브 상태 조회 — 타겟: 허브
    SET_PROTOCOL = "SET_PROTOCOL"  # 노드 IR 프로토콜 변경 — 타겟: 노드
    HUB_RESTART = "HUB_RESTART"  # 허브 재부팅(지우는 것 없음) — 타겟: 허브
    # 허브 화이트리스트 교체 — 타겟: 허브. 펌웨어로는 명령 묶음이 아니라 화이트리스트 메시지로 나간다
    SET_WHITELIST = "SET_WHITELIST"
