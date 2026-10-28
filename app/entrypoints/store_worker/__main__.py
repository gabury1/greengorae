"""`python -m app.entrypoints.store_worker` — 프로세스 틀 안에서 조립하고 루프를 돈다."""

import logging

from app.common.bootstrap import runtime
from app.common.config import Settings

logger = logging.getLogger(__name__)


def main() -> int:
    with runtime(Settings()):
        logger.info("store worker entrypoint: placeholder, nothing to run yet")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
