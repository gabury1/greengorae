"""`app.entrypoints.receiver` — 수신 프로세스의 진입점.

이 걸음에서는 프로세스 틀 안에서 뜨고, 조립한 둘과 멈춤 표시를 `run` 에 넘기고, 끝나는 것만 확인한다.
조립(`build`)의 본체는 다음 걸음이 채운다.
"""

from contextlib import contextmanager


def test_main_runs_inside_the_runtime_and_runs_what_build_returns(monkeypatch):
    import app.entrypoints.receiver.__main__ as entry

    events: list[str] = []
    subscriber, forwarder = object(), object()

    @contextmanager
    def fake_runtime(settings):
        events.append("enter")
        try:
            yield object()
        finally:
            events.append("exit")

    def fake_build(settings):
        events.append("build")
        return subscriber, forwarder

    def fake_run(got_subscriber, got_forwarder, stop):
        assert (got_subscriber, got_forwarder) == (subscriber, forwarder)
        assert stop.is_set() is False
        events.append("run")

    monkeypatch.setattr(entry, "runtime", fake_runtime)
    monkeypatch.setattr(entry, "build", fake_build)
    monkeypatch.setattr(entry, "run", fake_run)
    monkeypatch.setattr(entry.signal, "signal", lambda signum, handler: None)

    assert entry.main() == 0
    assert events == ["enter", "build", "run", "exit"]


def test_build_is_declared_but_not_wired_yet():
    from app.common.config import Settings
    from app.entrypoints.receiver.build import build

    try:
        build(Settings())
    except NotImplementedError:
        return
    raise AssertionError("build() 는 이 걸음에서 아직 조립하지 않는다")
