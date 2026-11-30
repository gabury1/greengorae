"""스키마 올리기의 시작점. `python -m app.entrypoints.migrate` 로 부른다.

`alembic upgrade head` 를 한 번 돌리고 끝난다. 두 갈래로 부른다.

    python -m app.entrypoints.migrate --on-start   앱 컨테이너 CMD 가 uvicorn 앞에서 부른다.
                                                   `TEMPIO_MIGRATE_ON_START` 가 거짓이면 건너뛴다
    python -m app.entrypoints.migrate              배포 앞에 한 번. 플래그와 상관없이 돈다

앱을 여러 대 띄워 한 대씩 바꿔 올리면, 컨테이너마다 시작할 때 스키마를 올리는 것은 맞지 않다 — 먼저
뜬 새 컨테이너가 스키마를 바꾸는 동안 다른 대의 옛 코드가 요청을 받는다. 그래서 컨테이너 시작 때는
끄고, 배포가 앱을 올리기 전에 따로 한 번 부른다. 옛 코드가 새 스키마에서도 돌아야 한다는 제약은 그대로다.
"""

import argparse
import logging
from pathlib import Path

from alembic.config import main as run_alembic

from app.common.bootstrap import runtime
from app.common.config import Settings

logger = logging.getLogger(__name__)

# 레포 뿌리의 alembic.ini. 이미지에서는 /app/alembic.ini 다.
ALEMBIC_INI = Path(__file__).resolve().parents[3] / "alembic.ini"


def main(argv: list[str] | None = None) -> int:
    """스키마를 head 로 올린다. `--on-start` 이고 플래그가 꺼져 있으면 건너뛴다.

    Returns:
        올렸거나 건너뛰었으면 0. alembic 이 실패하면 예외가 그대로 올라가 프로세스가 0 이 아닌 값으로
        끝나고, 앱 컨테이너 CMD 의 `&&` 가 uvicorn 을 띄우지 않는다.
    """
    parser = argparse.ArgumentParser(prog="python -m app.entrypoints.migrate")
    parser.add_argument(
        "--on-start",
        action="store_true",
        help="컨테이너 시작 때 부른다. TEMPIO_MIGRATE_ON_START 가 거짓이면 건너뛴다",
    )
    args = parser.parse_args(argv)
    settings = Settings()
    with runtime(settings):
        if args.on_start and not settings.migrate_on_start:
            logger.info(
                "컨테이너 시작 때 마이그레이션을 건너뛴다 — 배포 앞 단계가 돌린다",
                extra={
                    "_obs": {
                        "event": "migrate_on_start_skipped",
                        "log_group": "system",
                        "payload": {},
                    }
                },
            )
            return 0
        run_alembic(["-c", str(ALEMBIC_INI), "upgrade", "head"])
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
