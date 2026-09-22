"""domain · Enum — 장치 명령 상태."""

from enum import StrEnum


class CommandStatus(StrEnum):
    PENDING = "PENDING"  # 발행됐지만 아직 안 나갔다. 기본값
    SENT = "SENT"  # 장치로 내보냈다. 아직 응답 없음
    ACKED = "ACKED"  # 장치가 수신을 확인했다 — 성공 종착
    FAILED = "FAILED"  # 발행·전송·응답 중 실패 — 종착
    EXPIRED = "EXPIRED"  # 유효 시간 안에 응답이 없어 포기 — 종착
