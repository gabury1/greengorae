"""application · Result — 센서 보관 작업 한 번이 청크마다 무엇을 했는지."""

from pydantic import BaseModel

from app.core.ports.contracts.sensor_chunk import SensorChunk


class ArchiveFailure(BaseModel):
    """지우지 않고 남겨 둔 청크와 그 까닭. 어느 단계에서 멈췄는지가 까닭 앞머리에 있다."""

    chunk: SensorChunk
    reason: str


class ArchiveSensorReadingsResult(BaseModel):
    """`uploaded` 는 저장소에 올린 청크, `dropped` 는 그중 행 수를 맞춰 보고 DB 에서 지운 청크다.

    올렸는데 대조나 지우기가 실패한 청크는 `uploaded` 와 `failed` 에 둘 다 있다.
    """

    uploaded: list[SensorChunk]
    dropped: list[SensorChunk]
    failed: list[ArchiveFailure]
