"""`ArchiveSensorReadingsUsecase` — 기한 지난 센서 청크를 저장소에 올리고, 행 수가 같을 때만 지운다.

DB 와 저장소는 가짜 포트다. 청크 범위로 행을 뽑는 SQL · 청크 하나만 지우는 방법 · S3 호출은
통합 테스트가 실제 TimescaleDB 와 SeaweedFS 로 잰다. 여기서는 순서(뽑기 → 올리기 → 다시 읽어 대조 →
지우기)와 어느 단계에서 실패해도 지우지 않는다는 것을 본다.
"""

import csv
import gzip
import io
from datetime import UTC, datetime, timedelta

from app.core.application.ops.archive_sensor_readings_usecase import ArchiveSensorReadingsUsecase
from app.core.ports.contracts.sensor_chunk import SensorChunk

NOW = datetime(2026, 12, 1, 3, 0, tzinfo=UTC)
RETENTION = timedelta(days=30)


def day(offset_days: int) -> SensorChunk:
    """오늘(12-01) 0시에서 `offset_days` 일 전 하루짜리 청크."""
    start = datetime(2026, 12, 1, tzinfo=UTC) - timedelta(days=offset_days)
    return SensorChunk(start=start, end=start + timedelta(days=1))


class FakeChunkStore:
    def __init__(self, rows_by_chunk: dict[SensorChunk, int]) -> None:
        self.rows_by_chunk = dict(rows_by_chunk)
        self.dropped: list[SensorChunk] = []
        self.export_fails_for: set[SensorChunk] = set()
        self.drop_fails_for: set[SensorChunk] = set()

    def list_chunks(self) -> list[SensorChunk]:
        return sorted(self.rows_by_chunk, key=lambda chunk: chunk.start)

    def export_csv(self, chunk: SensorChunk) -> bytes:
        if chunk in self.export_fails_for:
            raise RuntimeError("copy failed")
        out = io.StringIO()
        writer = csv.writer(out, lineterminator="\n")
        writer.writerow(["id", "measured_at"])
        for index in range(self.rows_by_chunk[chunk]):
            writer.writerow([index, chunk.start.isoformat()])
        return out.getvalue().encode()

    def drop_chunk(self, chunk: SensorChunk) -> None:
        if chunk in self.drop_fails_for:
            raise RuntimeError("drop failed")
        self.dropped.append(chunk)
        del self.rows_by_chunk[chunk]


class FakeArchive:
    def __init__(self) -> None:
        self.objects: dict[str, bytes] = {}
        self.puts: list[str] = []
        self.put_fails_for: set[str] = set()
        self.truncate_to: int | None = None

    def put(self, key: str, body: bytes) -> None:
        if key in self.put_fails_for:
            raise RuntimeError("upload refused")
        self.puts.append(key)
        self.objects[key] = body

    def get(self, key: str) -> bytes:
        body = self.objects[key]
        if self.truncate_to is None:
            return body
        text = gzip.decompress(body).decode().splitlines()
        return gzip.compress("\n".join(text[: self.truncate_to + 1]).encode() + b"\n")


def make_usecase(store: FakeChunkStore, archive: FakeArchive) -> ArchiveSensorReadingsUsecase:
    return ArchiveSensorReadingsUsecase(store, archive, retention=RETENTION, clock=lambda: NOW)


def test_old_chunks_are_uploaded_then_dropped() -> None:
    old = day(40)
    store = FakeChunkStore({old: 3})
    archive = FakeArchive()

    result = make_usecase(store, archive).execute()

    assert result.uploaded == [old]
    assert result.dropped == [old]
    assert result.failed == []
    assert store.dropped == [old]
    assert list(archive.objects) == ["sensor_readings/2026/10/22.csv.gz"]


def test_the_object_is_a_gzipped_csv_with_the_header_line() -> None:
    old = day(40)
    store = FakeChunkStore({old: 2})
    archive = FakeArchive()

    make_usecase(store, archive).execute()

    body = gzip.decompress(archive.objects["sensor_readings/2026/10/22.csv.gz"]).decode()
    assert body.splitlines()[0] == "id,measured_at"
    assert len(body.splitlines()) == 3


def test_a_chunk_inside_the_retention_window_is_left_alone() -> None:
    inside = day(29)
    store = FakeChunkStore({inside: 5})
    archive = FakeArchive()

    result = make_usecase(store, archive).execute()

    assert result.uploaded == []
    assert result.dropped == []
    assert archive.puts == []
    assert store.rows_by_chunk == {inside: 5}


def test_a_chunk_straddling_the_cutoff_is_left_alone() -> None:
    # 기한 = 지금 - 30일 = 11-01 03:00. 10-31 청크는 기한 전에 끝나 대상이고, 기한을 걸친 청크는 아직 아니다.
    edge = day(31)
    straddling = SensorChunk(
        start=NOW - RETENTION - timedelta(hours=3), end=NOW - RETENTION + timedelta(hours=21)
    )
    store = FakeChunkStore({edge: 1, straddling: 1})

    result = make_usecase(store, FakeArchive()).execute()

    assert result.dropped == [edge]


def test_an_upload_failure_keeps_the_chunk_and_moves_on() -> None:
    bad, good = day(41), day(40)
    store = FakeChunkStore({bad: 2, good: 2})
    archive = FakeArchive()
    archive.put_fails_for.add("sensor_readings/2026/10/21.csv.gz")

    result = make_usecase(store, archive).execute()

    assert store.dropped == [good]
    assert result.dropped == [good]
    assert result.uploaded == [good]
    assert [failure.chunk for failure in result.failed] == [bad]
    assert "upload refused" in result.failed[0].reason
    assert bad in store.rows_by_chunk


def test_a_row_count_mismatch_keeps_the_chunk() -> None:
    old = day(40)
    store = FakeChunkStore({old: 4})
    archive = FakeArchive()
    archive.truncate_to = 3

    result = make_usecase(store, archive).execute()

    assert store.dropped == []
    assert result.dropped == []
    assert result.uploaded == [old]
    assert [failure.chunk for failure in result.failed] == [old]
    assert "4" in result.failed[0].reason and "3" in result.failed[0].reason


def test_an_export_failure_keeps_the_chunk_and_uploads_nothing_for_it() -> None:
    bad, good = day(41), day(40)
    store = FakeChunkStore({bad: 2, good: 2})
    store.export_fails_for.add(bad)
    archive = FakeArchive()

    result = make_usecase(store, archive).execute()

    assert archive.puts == ["sensor_readings/2026/10/22.csv.gz"]
    assert result.dropped == [good]
    assert [failure.chunk for failure in result.failed] == [bad]


def test_a_drop_failure_is_reported_but_the_upload_stays_counted() -> None:
    old = day(40)
    store = FakeChunkStore({old: 2})
    store.drop_fails_for.add(old)

    result = make_usecase(store, FakeArchive()).execute()

    assert result.uploaded == [old]
    assert result.dropped == []
    assert "drop failed" in result.failed[0].reason


def test_an_empty_chunk_is_archived_with_only_the_header_and_dropped() -> None:
    old = day(40)
    store = FakeChunkStore({old: 0})

    result = make_usecase(store, FakeArchive()).execute()

    assert result.dropped == [old]


def test_running_again_overwrites_the_same_key_and_drops_nothing_new() -> None:
    old = day(40)
    store = FakeChunkStore({old: 3})
    archive = FakeArchive()
    usecase = make_usecase(store, archive)
    first = usecase.execute()
    store.drop_fails_for.add(old)
    store.rows_by_chunk[old] = 3

    # 지우기가 실패한 날의 재실행: 같은 키에 같은 내용을 덮어쓴다.
    second = usecase.execute()

    assert first.dropped == [old]
    assert second.uploaded == [old]
    assert archive.puts == ["sensor_readings/2026/10/22.csv.gz"] * 2
    assert len(archive.objects) == 1


def test_a_second_run_after_success_finds_nothing() -> None:
    old = day(40)
    store = FakeChunkStore({old: 3})
    archive = FakeArchive()
    usecase = make_usecase(store, archive)
    usecase.execute()

    again = usecase.execute()

    assert again.uploaded == again.dropped == again.failed == []
    assert len(archive.puts) == 1
