"""센서 청크 저장소(outbound) 포트 정의. 보관 작업이 DB 에서 청크를 나열하고, 뽑고, 지운다."""

from typing import Protocol

from app.core.ports.contracts.sensor_chunk import SensorChunk


class SensorChunkStore(Protocol):
    def list_chunks(self) -> list[SensorChunk]:
        """지금 있는 청크를 시작 시각 오름차순으로 돌려준다."""
        ...

    def export_csv(self, chunk: SensorChunk) -> bytes:
        """청크 범위의 행을 헤더 줄이 붙은 CSV 로 돌려준다. 행은 `measured_at, id` 오름차순이다.

        Raises:
            뽑지 못하면 구현의 예외가 그대로 올라간다.
        """
        ...

    def drop_chunk(self, chunk: SensorChunk, *, expected_rows: int) -> None:
        """그 청크 하나만 지운다. 이웃 청크의 행은 건드리지 않는다.

        지우기 직전에 그 범위를 쓰기 막고 행 수를 다시 센다. `expected_rows`(올린 행 수)와 다르면
        — 뽑은 뒤 늦은 보고가 들어왔다 — 아무것도 지우지 않는다.

        Raises:
            지울 청크를 정확히 하나 찾지 못했거나 다시 센 행 수가 `expected_rows` 와 다르면 예외.
            아무것도 지우지 않은 채다.
        """
        ...
