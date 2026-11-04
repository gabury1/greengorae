"""ports · Contract — 스케줄 큐 메시지 한 건의 본문. 앱 틱(AWS 는 EventBridge)과 스케줄러가 넣고 스케줄러가 읽는다.

제어 워커가 꺼내는 작업(`control_job.py`)과 섞지 않는다. 바탕 `QueueJob` 만 같이 물려받고, 넣는 창구는
`JobQueue` 하나다. 계약 원본은 판 문서 `2단계 — 스케줄러 워커` 「메시지 계약」이다.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Annotated, ClassVar, Literal, Union

from pydantic import Field, TypeAdapter, field_serializer, field_validator, model_validator

from app.core.ports.contracts.queue_job import QueueJob, QueueName


class ScheduleJob(QueueJob):
    """스케줄러에게 시킬 일 한 건. 종류는 아래 둘이고 `from_json` 이 `kind` 로 가른다.

    `tick_at` 은 틱 경계 시각이다(처리 시각이 아니다). 같은 신호가 두 번 와도 같은 키가 된다.
    `buckets` 는 매장을 몇 몫으로 나누나다. 코드와 DB 는 이 수를 모르고 메시지가 들고 온다.
    """

    tick_at: datetime
    buckets: int = Field(ge=1)

    @classmethod
    def from_json(cls, text: str) -> ScheduleJob:
        """JSON 문자열을 종류에 맞는 작업으로 되돌린다.

        Raises:
            ValueError: JSON 이 아니거나, 모르는 `kind` · `version` 이거나, 그 종류의 칸이 모자라거나 틀리면
                (pydantic `ValidationError` 는 `ValueError` 의 하위다).
        """
        return _JOB.validate_json(text)

    @field_validator("tick_at")
    @classmethod
    def _tick_at_is_aware(cls, tick_at: datetime) -> datetime:
        # naive 는 어느 시간대인지 알 수 없어 키로 쓸 수 없다.
        if tick_at.tzinfo is None or tick_at.utcoffset() is None:
            raise ValueError("tick_at 은 시간대가 있는 datetime 이어야 한다")
        return tick_at

    @field_serializer("tick_at")
    def _tick_at_as_utc_z(self, tick_at: datetime) -> str:
        # `ScheduledControlJob.tick_at` 과 같은 모양 하나로 고정한다.
        return tick_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class ScheduleTriggerJob(ScheduleJob):
    """계산 시작 신호 하나. 스케줄러가 `buckets` 개 bucket 작업으로 펼친다."""

    queue_name: ClassVar[QueueName] = QueueName.SCHEDULE_TRIGGER

    kind: Literal["trigger"] = "trigger"


class ScheduleBucketJob(ScheduleJob):
    """계산 시작 신호 하나의 `k` 번째 몫. 매장은 `hashtext(id) % buckets = k` 로 고른다."""

    queue_name: ClassVar[QueueName] = QueueName.SCHEDULE_BUCKET

    kind: Literal["bucket"] = "bucket"
    k: int = Field(ge=0)

    @model_validator(mode="after")
    def _k_is_one_of_the_buckets(self) -> ScheduleBucketJob:
        if self.k >= self.buckets:
            raise ValueError("k 는 0 부터 buckets - 1 까지다")
        return self


_JOB: TypeAdapter[ScheduleJob] = TypeAdapter(
    Annotated[Union[ScheduleTriggerJob, ScheduleBucketJob], Field(discriminator="kind")]
)
