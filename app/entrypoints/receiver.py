"""수신 진입점 — 브로커에서 보고를 받아 큐에 넣는 프로세스.

DB 를 모른다. 조립은 이 파일의 `build` 가 직접 한다(객체 셋뿐이라 컨테이너를 거치지 않는다).
"""

import logging

from app.common.bootstrap import runtime
from app.common.config import Settings

logger = logging.getLogger(__name__)


def build(settings: Settings):
    """큐 어댑터 · 묶음 전송기 · 구독기를 잇는다. 다음 걸음에서 채운다."""
    raise NotImplementedError("receiver build is not wired yet")


def main() -> int:
    with runtime(Settings()):
        logger.info("receiver entrypoint: placeholder, nothing to run yet")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
