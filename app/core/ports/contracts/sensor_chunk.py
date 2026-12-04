"""ports · Contract — 센서 보관 작업이 한 번에 다루는 시간 청크 하나."""

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class SensorChunk(BaseModel):
    """`[start, end)` 범위의 청크. 시각은 UTC 이고, 같은 범위면 같은 청크다(해시 가능)."""

    model_config = ConfigDict(frozen=True)

    start: datetime
    end: datetime
