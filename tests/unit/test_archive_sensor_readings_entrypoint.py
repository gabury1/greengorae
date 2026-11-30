"""`app.entrypoints.sensor_archive` — 크론이 하루 한 번 부르는 한 번 실행과 람다 핸들러.

종료 코드가 크론의 성공 · 실패 알림이다. 청크 하나라도 못 지웠으면 0 이 아니다.
"""

import pytest

import app.entrypoints.sensor_archive.__main__ as entry
from app.common.config import Settings
from app.core.application.ops.result.archive_sensor_readings_result import (
    ArchiveFailure,
    ArchiveSensorReadingsResult,
)
from app.core.ports.contracts.sensor_chunk import SensorChunk
from app.entrypoints.sensor_archive.build import build

CHUNK = SensorChunk.model_validate({"start": "2026-10-22T00:00:00Z", "end": "2026-10-23T00:00:00Z"})


class FakeUsecase:
    def __init__(self, result: ArchiveSensorReadingsResult) -> None:
        self.result = result

    def execute(self) -> ArchiveSensorReadingsResult:
        return self.result


class FakeSettings:
    sensor_archive_bucket = "bucket"


@pytest.fixture()
def settings(monkeypatch) -> FakeSettings:
    fake = FakeSettings()
    monkeypatch.setattr(entry, "Settings", lambda: fake)
    monkeypatch.setattr(entry, "runtime", lambda settings: __import__("contextlib").nullcontext())
    return fake


def test_exit_code_is_zero_when_every_chunk_was_dropped(monkeypatch, settings) -> None:
    ok = ArchiveSensorReadingsResult(uploaded=[CHUNK], dropped=[CHUNK], failed=[])
    monkeypatch.setattr(entry, "build", lambda settings: FakeUsecase(ok))

    assert entry.main() == 0


def test_exit_code_is_one_when_a_chunk_failed(monkeypatch, settings) -> None:
    bad = ArchiveSensorReadingsResult(
        uploaded=[], dropped=[], failed=[ArchiveFailure(chunk=CHUNK, reason="upload: boom")]
    )
    monkeypatch.setattr(entry, "build", lambda settings: FakeUsecase(bad))

    assert entry.main() == 1


def test_exit_code_is_two_without_a_bucket(monkeypatch, settings) -> None:
    settings.sensor_archive_bucket = ""
    monkeypatch.setattr(entry, "build", lambda settings: pytest.fail("must not build"))

    assert entry.main() == 2


def test_the_new_settings_have_the_agreed_defaults(monkeypatch) -> None:
    for name in (
        "TEMPIO_SENSOR_ARCHIVE_BUCKET",
        "TEMPIO_S3_ENDPOINT_URL",
        "TEMPIO_SENSOR_ARCHIVE_RETENTION_DAYS",
    ):
        monkeypatch.delenv(name, raising=False)

    settings = Settings(_env_file=None)

    assert settings.sensor_archive_bucket == ""
    assert settings.s3_endpoint_url == ""
    assert settings.sensor_archive_retention_days == 30


def test_build_wires_the_retention_from_settings() -> None:
    settings = Settings(_env_file=None, sensor_archive_bucket="b", sensor_archive_retention_days=45)

    usecase = build(settings)

    assert usecase.retention.days == 45
