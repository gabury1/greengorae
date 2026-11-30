"""센서 보관 프로세스의 시작점 — `python -m app.entrypoints.sensor_archive`.

크론이 하루 한 번 부른다. 기한 지난 청크를 한 번 처리하고 끝나며, 종료 코드가 성공 · 실패 알림이다.
조립은 `build.py` 가 직접 한다.
"""

import logging

from app.common.bootstrap import runtime
from app.common.config import Settings
from app.entrypoints.sensor_archive.build import build

logger = logging.getLogger(__name__)


def main() -> int:
    """기한 지난 청크를 올리고 지운다.

    Returns:
        전부 처리했으면 0, 청크 하나라도 지우지 못하고 남겼으면 1, 버킷이 비어 뜨지 못하면 2.
    """
    settings = Settings()
    with runtime(settings):
        if not settings.sensor_archive_bucket:
            logger.error(
                "버킷 이름이 비어 있어 센서 보관을 하지 않는다: TEMPIO_SENSOR_ARCHIVE_BUCKET",
                extra={
                    "_obs": {
                        "event": "sensor_archive_config_invalid",
                        "log_group": "system",
                        "payload": {"missing": ["TEMPIO_SENSOR_ARCHIVE_BUCKET"]},
                    }
                },
            )
            return 2
        result = build(settings).execute()
        return 1 if result.failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
