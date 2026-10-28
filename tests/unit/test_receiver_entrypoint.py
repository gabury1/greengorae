"""`app.entrypoints.receiver` — 수신 프로세스의 진입점.

이 걸음(자리)에서는 프로세스 틀 안에서 뜨고 바로 끝나는 것만 확인한다.
조립(`build`)의 본체는 다음 걸음이 채운다.
"""

from contextlib import contextmanager


def test_main_runs_inside_the_runtime_and_exits_zero(monkeypatch):
    import app.entrypoints.receiver as receiver

    events: list[str] = []

    @contextmanager
    def fake_runtime(settings):
        events.append("enter")
        try:
            yield object()
        finally:
            events.append("exit")

    monkeypatch.setattr(receiver, "runtime", fake_runtime)

    assert receiver.main() == 0
    assert events == ["enter", "exit"]


def test_build_is_declared_but_not_wired_yet():
    from app.common.config import Settings
    import app.entrypoints.receiver as receiver

    try:
        receiver.build(Settings())
    except NotImplementedError:
        return
    raise AssertionError("build() 는 이 걸음에서 아직 조립하지 않는다")
