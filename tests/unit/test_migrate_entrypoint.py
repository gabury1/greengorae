"""`app.entrypoints.migrate` — 스키마를 `alembic upgrade head` 로 올리는 한 번짜리 진입점.

두 갈래로 부른다.
- 컨테이너 시작(`--on-start`): `TEMPIO_MIGRATE_ON_START` 가 거짓이면 건너뛴다. 기본은 돈다(지금 동작).
- 배포 앞 한 번(인자 없음): 플래그와 상관없이 돈다. 롤링 배포는 앱을 올리기 전에 이것을 한 번 부른다.
"""

from contextlib import contextmanager
from pathlib import Path

import pytest

import app.entrypoints.migrate.__main__ as entry
from app.common.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _no_logging_setup(monkeypatch):
    # 진짜 `runtime` 은 루트 로거를 갈아 끼우고 수준을 바꾼다. 다른 테스트의 caplog 로 번지지 않게 막는다.
    @contextmanager
    def fake_runtime(settings):
        yield object()

    monkeypatch.setattr(entry, "runtime", fake_runtime)


@pytest.fixture()
def calls(monkeypatch) -> list[list[str]]:
    calls: list[list[str]] = []
    monkeypatch.setattr(entry, "run_alembic", lambda argv: calls.append(argv))
    return calls


def _settings(monkeypatch, **values) -> None:
    monkeypatch.setattr(entry, "Settings", lambda: Settings(**values))


def test_migrate_on_start_defaults_to_on() -> None:
    assert Settings().migrate_on_start is True


def test_on_start_runs_the_upgrade_by_default(monkeypatch, calls) -> None:
    _settings(monkeypatch)

    assert entry.main(["--on-start"]) == 0
    assert calls == [["-c", str(REPO_ROOT / "alembic.ini"), "upgrade", "head"]]


def test_on_start_skips_when_the_flag_is_off(monkeypatch, calls) -> None:
    _settings(monkeypatch, migrate_on_start=False)

    assert entry.main(["--on-start"]) == 0
    assert calls == []


def test_without_on_start_it_runs_even_when_the_flag_is_off(monkeypatch, calls) -> None:
    # 배포 앞에 한 번 돌리는 단계다. 컨테이너 시작을 끈 플래그가 이 단계까지 끄면 스키마가 안 오른다.
    _settings(monkeypatch, migrate_on_start=False)

    assert entry.main([]) == 0
    assert len(calls) == 1


def test_a_failed_upgrade_is_not_swallowed(monkeypatch) -> None:
    _settings(monkeypatch)

    def boom(argv):
        raise RuntimeError("db down")

    monkeypatch.setattr(entry, "run_alembic", boom)

    with pytest.raises(RuntimeError):
        entry.main(["--on-start"])


def test_the_image_starts_the_app_through_the_on_start_gate() -> None:
    # 앱 컨테이너 CMD 는 이 진입점을 `--on-start` 로 먼저 부르고, 성공해야 uvicorn 을 띄운다.
    dockerfile = (REPO_ROOT / "Dockerfile").read_text()
    cmd = next(line for line in dockerfile.splitlines() if line.startswith("CMD "))

    assert "python -m app.entrypoints.migrate --on-start &&" in cmd
    assert "alembic upgrade head" not in cmd
    assert cmd.index("app.entrypoints.migrate") < cmd.index("uvicorn app.main:app")
