"""ports · Contract — 와치독 큐 메시지 한 건의 본문. 앱 틱(AWS 는 EventBridge)이 넣고 와치독 워커가 읽는다.

제어 · 스케줄 작업과 섞지 않는다. 바탕 `QueueJob` 만 같이 물려받고, 넣는 창구는 `JobQueue` 하나다.
계약 원본은 판 문서 `2단계 — 와치독 워커` 「메시지 계약」이다.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import ClassVar, Literal

from pydantic import field_serializer, field_validator

from app.core.ports.contracts.queue_job import QueueJob, QueueName


class WatchdogJob(QueueJob):
    """점검 한 번. 와치독 워커가 받아 점검을 차례로 돈다.

    `at` 은 점검 기준 시각이다(처리 시각이 아니다). 늦게 처리돼도 기준이 처리 시각으로 밀리지 않는다.
    """

    queue_name: ClassVar[QueueName] = QueueName.WATCHDOG_CHECK

    kind: Literal["watchdog"] = "watchdog"
    at: datetime

    @classmethod
    def from_json(cls, text: str) -> WatchdogJob:
        """JSON 문자열을 작업으로 되돌린다.

        Raises:
            ValueError: JSON 이 아니거나, 모르는 `kind` · `version` 이거나, `at` 이 없거나 틀리면
                (pydantic `ValidationError` 는 `ValueError` 의 하위다).
        """
        return cls.model_validate_json(text)

    @field_validator("at")
    @classmethod
    def _at_is_aware(cls, at: datetime) -> datetime:
        # naive 는 어느 시간대인지 알 수 없어 기준 시각으로 쓸 수 없다.
        if at.tzinfo is None or at.utcoffset() is None:
            raise ValueError("at 은 시간대가 있는 datetime 이어야 한다")
        return at

    @field_serializer("at")
    def _at_as_utc_z(self, at: datetime) -> str:
        # 스케줄 작업의 `tick_at` 과 같은 모양 하나로 고정한다.
        return at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")
