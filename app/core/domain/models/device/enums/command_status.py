"""domain · Enum — 장치 명령 상태.

명령 한 건이 생애의 어디까지 왔는지를 가르는 어휘. `device_commands.status` 컬럼이 담는
값의 정본이다.

- 상태는 한 방향으로만 흐른다: `PENDING` → `SENT` → `ACKED`. 어느 지점에서든 `FAILED` ·
  `EXPIRED` 로 끝날 수 있고, 끝난 것은 되돌아오지 않는다.
- 저장 제약과 짝이다 — `ck_device_commands_status` 가 같은 목록을 들고 있고, 두 CHECK 가
  전이에 딸린 시각까지 강제한다(`SENT`/`ACKED` 면 `sent_at` 필수, `ACKED` 면 `acked_at` 필수).
  그 규칙은 `DeviceCommand` 엔티티가 함께 진다.
"""

from enum import StrEnum


class CommandStatus(StrEnum):
    PENDING = "PENDING"  # 발행됐지만 아직 안 나갔다. 기본값
    SENT = "SENT"  # 장치로 내보냈다. 아직 응답 없음
    ACKED = "ACKED"  # 장치가 수신을 확인했다 — 성공 종착
    FAILED = "FAILED"  # 발행·전송·응답 중 실패 — 종착
    EXPIRED = "EXPIRED"  # 유효 시간 안에 응답이 없어 포기 — 종착
