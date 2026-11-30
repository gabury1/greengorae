"""application · Usecase — 기한 지난 센서 청크를 저장소에 올리고, 행 수가 같을 때만 DB 에서 지운다."""

import csv
import gzip
import io
import logging
from datetime import datetime, timedelta
from typing import Callable

from app.common.clock import utc_now
from app.core.application.ops.result.archive_sensor_readings_result import (
    ArchiveFailure,
    ArchiveSensorReadingsResult,
)
from app.core.ports.contracts.sensor_chunk import SensorChunk
from app.core.ports.external.object_archive import ObjectArchive
from app.core.ports.external.sensor_chunk_store import SensorChunkStore

logger = logging.getLogger(__name__)


def object_key(chunk: SensorChunk) -> str:
    """청크 시작 시각(UTC) 날짜가 키다. 같은 날을 다시 올리면 같은 키를 덮어쓴다."""
    return f"sensor_readings/{chunk.start:%Y/%m/%d}.csv.gz"


def row_count(csv_bytes: bytes) -> int:
    """헤더 줄을 뺀 레코드 수. 줄 수가 아니라 CSV 레코드로 센다(따옴표 안 줄바꿈)."""
    records = sum(1 for _ in csv.reader(io.StringIO(csv_bytes.decode())))
    return max(records - 1, 0)


class ArchiveSensorReadingsUsecase:
    """보관 기한보다 오래된 청크를 하나씩 올리고 지운다. 한 청크의 실패는 다음 청크를 막지 않는다.

    DB 가 정본이므로 지우는 쪽이 늘 마지막이다. 올린 사본을 다시 읽어 센 행 수가 DB 에서 뽑은 수와
    같을 때만 지운다.
    """

    def __init__(
        self,
        chunk_store: SensorChunkStore,
        object_archive: ObjectArchive,
        *,
        retention: timedelta,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.chunk_store = chunk_store
        self.object_archive = object_archive
        self.retention = retention
        self.clock = clock

    def execute(self) -> ArchiveSensorReadingsResult:
        """기한(지금 - `retention`) 전에 끝난 청크를 오래된 것부터 처리한다.

        1. 청크를 나열하고, 기한 안으로 걸치거나 들어온 청크는 건드리지 않는다
        2. 청크 범위의 행을 CSV 로 뽑아 행 수를 세고, gzip 해 청크 시작 날짜 키로 올린다. 키가 같으면
           덮어쓰므로 같은 날을 다시 돌려도 안전하다(gzip 시각을 0 으로 고정해 내용도 같다)
        3. 올린 객체를 다시 읽어 센 행 수가 DB 에서 센 수와 같을 때만 지우기로 간다. 지우기는 그 청크를
           쓰기 막고 DB 행 수를 한 번 더 세어 올린 수와 같을 때만 지운다(뽑은 뒤 늦은 보고가 들어오면 남겨
           두고, 다음 실행이 새 행까지 담아 다시 올린다)
        4. 어느 단계든 실패하면 그 청크는 지우지 않고 까닭을 남겨 다음 청크로 간다
        """
        cutoff = self.clock() - self.retention
        uploaded: list[SensorChunk] = []
        dropped: list[SensorChunk] = []
        failed: list[ArchiveFailure] = []

        # 1
        old_chunks = [chunk for chunk in self.chunk_store.list_chunks() if chunk.end <= cutoff]
        for chunk in old_chunks:
            step = "export"
            try:
                # 2
                exported = self.chunk_store.export_csv(chunk)
                expected = row_count(exported)
                key = object_key(chunk)
                step = "upload"
                self.object_archive.put(key, gzip.compress(exported, mtime=0))
                uploaded.append(chunk)
                # 3
                step = "verify"
                stored = row_count(gzip.decompress(self.object_archive.get(key)))
                if stored != expected:
                    raise ValueError(f"행 수 불일치: DB {expected}, 저장소 {stored}")
                step = "drop"
                self.chunk_store.drop_chunk(chunk, expected_rows=expected)
                dropped.append(chunk)
            except Exception as exc:
                # 4
                reason = f"{step}: {type(exc).__name__}: {exc}"
                failed.append(ArchiveFailure(chunk=chunk, reason=reason))
                logger.error(
                    "sensor chunk archive failed: %s %s",
                    chunk.start.isoformat(),
                    reason,
                    extra={
                        "_obs": {
                            "event": "sensor_archive_chunk_failed",
                            "log_group": "system",
                            "payload": {"chunk_start": chunk.start.isoformat(), "reason": reason},
                        }
                    },
                )

        logger.info(
            "센서 청크 보관",
            extra={
                "_obs": {
                    "event": "sensor_archive_done",
                    "log_group": "system",
                    "payload": {"uploaded": len(uploaded), "dropped": len(dropped), "failed": len(failed)},
                }
            },
        )
        return ArchiveSensorReadingsResult(uploaded=uploaded, dropped=dropped, failed=failed)
