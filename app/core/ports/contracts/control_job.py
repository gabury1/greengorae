"""ports · Contract — 제어 큐 메시지 한 건의 본문. 앱 · 스케줄러 · 와치독이 넣고 제어 워커가 읽는다.

명령 자체가 아니라 id 만 싣는다. 명령 본문은 넣기 전에 DB 에 커밋돼 있고, 제어 워커가 DB 에서
읽어 지금 상태를 보고 보낸다. 계약 원본은 판 문서 `2단계 — 제어 워커` 「메시지 계약」이다.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, ClassVar, Literal, Union
from uuid import UUID

from pydantic import Field, TypeAdapter, field_serializer, field_validator

from app.core.ports.contracts.queue_job import QueueJob, QueueName


class ControlJob(QueueJob):
    """제어 워커에게 시킬 일 한 건. `QueueJob` 을 상속하고, 아래 두 종류가 이 클래스를 다시 상속한다.

    종류는 `kind` 필드로 가른다. `from_json` 이 `kind` 를 보고 두 하위 클래스 중 하나로 만들어 준다.

    큐는 둘이다. 사람이 누른 것(수동 제어 · 설정 · 화이트리스트)은 수동 명령 큐에, 틱이 계산한 묶음은
    자동 명령 큐에 들어간다. 제어 워커는 수동 명령 큐를 먼저 비운다.
    """

    @classmethod
    def from_json(cls, text: str) -> ControlJob:
        """JSON 문자열을 종류에 맞는 작업으로 되돌린다.

        Raises:
            ValueError: JSON 이 아니거나, 모르는 `kind` · `version` 이거나, 그 종류의 칸이 모자라면
                (pydantic `ValidationError` 는 `ValueError` 의 하위다).
        """
        return _JOB.validate_json(text)


class ManualControlJob(ControlJob):
    """`device_commands` 행 하나를 보내는 작업. 수동 제어 · 설정 명령 · 화이트리스트가 이 한 종류를 같이 쓴다.

    무엇을 보낼지(종류 · 본문 · 대상)는 행이 들고 있고, 여기에는 행의 id 만 싣는다.
    """

    queue_name: ClassVar[QueueName] = QueueName.MANUAL_COMMAND

    kind: Literal["manual"] = "manual"
    command_id: UUID


class ScheduledControlJob(ControlJob):
    """스케줄러가 기록한 명령 묶음을 보내는 작업. 버킷 하나가 메시지 하나이고, 200KB 를 넘을 때만 쪼갠다.

    `tick_at` · `k` · `part` 는 이 메시지를 가리키는 값이라, 어디까지 보냈는지 적어 두는 키가 된다.
    `command_ids` 는 스케줄러가 넣은 순서 그대로이고, 보낸 위치는 이 순서로 센다.
    """

    queue_name: ClassVar[QueueName] = QueueName.AUTO_COMMAND

    kind: Literal["scheduled"] = "scheduled"
    tick_at: datetime
    k: int
    part: int
    command_ids: list[UUID]

    @field_validator("tick_at")
    @classmethod
    def _tick_at_is_aware(cls, tick_at: datetime) -> datetime:
        # naive 는 어느 시간대인지 알 수 없어 키로 쓸 수 없다.
        if tick_at.tzinfo is None or tick_at.utcoffset() is None:
            raise ValueError("tick_at 은 시간대가 있는 datetime 이어야 한다")
        return tick_at

    @field_serializer("tick_at")
    def _tick_at_as_utc_z(self, tick_at: datetime) -> str:
        # `ReportItem.received_at` 과 같은 모양 하나로 고정한다.
        return tick_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


_JOB: TypeAdapter[ControlJob] = TypeAdapter(
    Annotated[Union[ManualControlJob, ScheduledControlJob], Field(discriminator="kind")]
)
