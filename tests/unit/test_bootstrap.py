"""`app.common.bootstrap.runtime` — 진입점 넷이 같이 쓰는 프로세스 틀(설정·로깅의 켜기·끄기).

DB 엔진은 여기 없다. 그 사실은 import-linter 계약 「수신 진입점은 DB·조립기를 모른다」가 든다.
"""

import pytest

from app.common.config import Settings


class _FakeLoggingHandle:
    def __init__(self):
        self.events: list[str] = []

    def start(self):
        self.events.append("start")

    def stop(self):
        self.events.append("stop")


def _fake_setup_logging(monkeypatch):
    """루트 로거를 건드리지 않게 `setup_logging` 을 기록만 하는 가짜로 바꾼다."""
    seen: list[Settings | None] = []
    handle = _FakeLoggingHandle()

    def fake_setup_logging(settings=None):
        seen.append(settings)
        return handle

    import app.common.bootstrap as bootstrap

    monkeypatch.setattr(bootstrap, "setup_logging", fake_setup_logging)
    return seen, handle


def test_logging_is_set_up_with_the_same_settings_and_started_inside_the_block(monkeypatch):
    from app.common.bootstrap import runtime

    seen, handle = _fake_setup_logging(monkeypatch)
    settings = Settings()

    with runtime(settings) as rt:
        assert rt.settings is settings
        assert rt.logging_handle is handle
        assert handle.events == ["start"]

    assert seen == [settings]
    assert handle.events == ["start", "stop"]


def test_logging_is_stopped_even_when_the_block_raises(monkeypatch):
    from app.common.bootstrap import runtime

    _, handle = _fake_setup_logging(monkeypatch)

    with pytest.raises(RuntimeError):
        with runtime(Settings()):
            raise RuntimeError("boom")

    assert handle.events == ["start", "stop"]


def test_runtime_carries_no_engine():
    """엔진은 저장소를 조립하는 쪽 몫. 「sqlalchemy 를 import 하지 않는다」는 import-linter 계약이 든다."""
    from app.common.bootstrap import Runtime

    assert "engine" not in Runtime.__dataclass_fields__
