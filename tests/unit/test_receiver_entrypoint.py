"""`app.entrypoints.receiver` — 수신 프로세스의 진입점.

프로세스 틀 안에서 뜨고, 조립한 둘과 멈춤 표시를 `run` 에 넘기고, 끝나는 것만 확인한다.
조립(`build`)은 tests/unit/test_receiver_build.py 가 잰다.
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
