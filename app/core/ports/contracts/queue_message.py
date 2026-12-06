"""ports · Contract — 메시지 큐를 오가는 데이터. 수신이 싣고 저장 워커가 푼다."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, field_serializer, field_validator


class QueueMessage(BaseModel):
    """큐에서 꺼낸 메시지 한 건. `handle` 은 `MessageQueue.complete` 에 돌려줄 영수증이다."""

    model_config = ConfigDict(frozen=True)

    body: str
    handle: str
    received_count: int  # 이 메시지를 꺼낸 횟수(이번 포함). 2 이상이면 앞선 처리가 지우지 못한 것이다
    sent_at_ms: int | None = None  # 큐가 받은 시각(epoch ms). 큐가 알려 주지 않으면 None


class ReportItem(BaseModel):
    """허브 보고 한 건. `raw` 는 브로커에서 받은 원문 그대로다 — 파싱은 저장 워커의 몫이다."""

    model_config = ConfigDict(frozen=True)

    hub_mac: str
    received_at: datetime
    raw: str

    @field_validator("received_at")
    @classmethod
    def _received_at_is_aware(cls, received_at: datetime) -> datetime:
        # naive 는 어느 시간대인지 알 수 없어 `Z` 를 붙여 내보낼 수 없다.
        if received_at.tzinfo is None or received_at.utcoffset() is None:
            raise ValueError("received_at 은 시간대가 있는 datetime 이어야 한다")
        return received_at

    @field_serializer("received_at")
    def _received_at_as_utc_z(self, received_at: datetime) -> str:
        # pydantic 기본 직렬화는 `+00:00` 을 내고 마이크로초가 0 이면 생략한다. wire 는
        # 항상 UTC · `Z` · 마이크로초 6자리로 고정한다 — 읽는 쪽이 모양 하나만 알면 되게.
        return received_at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


class ReportBatch(BaseModel):
    """큐 메시지 한 통의 본문. `v` 는 wire 버전이라 모르는 값은 `from_json` 이 거절한다."""

    model_config = ConfigDict(frozen=True)

    v: Literal[1] = 1
    items: list[ReportItem]

    def to_json(self) -> str:
        return self.model_dump_json()

    @classmethod
    def from_json(cls, text: str) -> ReportBatch:
        """JSON 문자열을 되돌린다.

        Raises:
            ValueError: JSON 이 아니거나, 모양이 다르거나, `v` 가 아는 버전이 아니면
                (pydantic `ValidationError` 는 `ValueError` 의 하위다).
        """
        return cls.model_validate_json(text)
