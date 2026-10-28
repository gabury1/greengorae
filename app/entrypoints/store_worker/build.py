"""저장 워커 조립 — 엔진 · 저장소 · 도메인 서비스 · usecase · 큐 소비자를 잇는다.

앱의 조립기(container)를 거치지 않는다. 저장 워커가 쓰는 것은 저장소 몇과 서비스 몇뿐이라
앱의 객체그래프를 통째로 올릴 까닭이 없다.
"""

from app.common.config import Settings


def build(settings: Settings):
    """큐를 도는 걸음에서 채운다."""
    raise NotImplementedError("store worker build is not wired yet")
