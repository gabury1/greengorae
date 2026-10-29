"""진입점 넷(앱·수신·저장 워커·제어 워커)이 같이 쓰는 프로세스 틀 — 설정과 로깅의 켜기·끄기."""

from collections.abc import Generator
from contextlib import contextmanager
from dataclasses import dataclass

from app.common.config import Settings
from app.common.logging import LoggingHandle, setup_logging


@dataclass(frozen=True)
class Runtime:
    settings: Settings
    logging_handle: LoggingHandle


@contextmanager
def runtime(settings: Settings) -> Generator[Runtime]:
    """`with runtime(settings) as rt:` 안에서 로깅이 켜져 있고, 블록을 어떻게 나가든 꺼진다.

    DB 엔진은 여기 두지 않는다. sqlalchemy 가 여기 들어오면 수신 진입점까지 DB 라이브러리를
    끌고 가게 된다(import-linter 「수신 진입점은 DB·조립기를 모른다」). 엔진은 저장소를 조립하는
    쪽이 만든다. 트레이싱도 FastAPI 앱 객체가 있어야 붙어 앱 진입점 몫이다.

    Args:
        settings: 로깅 설정을 읽을 설정.

    Returns:
        설정과 로깅 핸들을 담은 `Runtime` 을 내주는 컨텍스트.
    """
    handle = setup_logging(settings)
    handle.start()
    try:
        yield Runtime(settings=settings, logging_handle=handle)
    finally:
        handle.stop()
