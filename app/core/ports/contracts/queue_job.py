"""ports · Contract — 작업 큐에 넣는 작업의 바탕 타입. 작업 종류마다 넣을 큐가 정해져 있다.

제어 작업(`control_job.py`)과 스케줄 · 와치독 작업이 이 바탕을 물려받는다. 넣는 창구
`JobQueue` 는 하나이고, 작업의 `queue_name` 이 넣을 큐를 정한다.
"""

from enum import StrEnum
from typing import ClassVar, Literal

from pydantic import BaseModel, ConfigDict


class QueueName(StrEnum):
    """작업을 넣을 큐. 값 하나가 SQS 큐 하나다(큐 이름은 `greengorae-` 뒤에 이 값을 `-` 로 이은 것)."""

    MANUAL_COMMAND = "manual_command"  # 사람이 누른 명령(수동 제어 · 설정 · 화이트리스트). 제어 워커가 보낸다
    AUTO_COMMAND = "auto_command"  # 스케줄러가 계산한 명령 묶음. 제어 워커가 보낸다
    SCHEDULE_TRIGGER = (
        "schedule_trigger"  # EventBridge 가 5분마다 넣는 계산 시작 신호. 스케줄러가 버킷으로 펼친다
    )
    SCHEDULE_BUCKET = "schedule_bucket"  # 버킷 하나의 매장을 계산하라는 작업. 스케줄러가 명령을 만든다
    WATCHDOG_CHECK = "watchdog_check"  # EventBridge 가 1분마다 넣는 점검 신호. 와치독이 안 나간 명령을 찾는다


class QueueJob(BaseModel):
    """작업 한 건의 바탕 클래스. 작업 종류는 모두 이 클래스를 **상속**한다.

    상속 관계:
        QueueJob
          └─ ControlJob(제어 워커가 받는 작업) ─ ManualControlJob · ScheduledControlJob
          └─ 스케줄 · 와치독 작업(스케줄러 · 와치독 워커가 더한다)

    하위 클래스는 `queue_name` 값과 자기 필드만 정한다. `version` · `to_json` · 불변(frozen)은 여기서 물려받는다.
    """

    model_config = ConfigDict(frozen=True)

    # 이 작업을 넣을 큐 이름. 하위 클래스마다 값이 하나로 정해져 있다(인스턴스마다 다르지 않다).
    # 클래스 변수(ClassVar)라 JSON 본문에는 실리지 않는다. 어느 큐에서 꺼냈는지가 곧 그 값이다.
    queue_name: ClassVar[QueueName]

    # 본문 형식의 버전. 본문 모양을 바꾸면 2 로 올린다. 읽는 쪽은 모르는 버전을 거절해서, 옛 워커가
    # 새 모양의 메시지를 잘못 읽지 않게 한다(보고 큐의 `ReportBatch.v` 와 같은 장치).
    version: Literal[1] = 1

    def to_json(self) -> str:
        return self.model_dump_json()
