"""센서 보관 람다의 시작점. 핸들러 경로는 `app.entrypoints.sensor_archive.lambda_handler.handler` 다.

같은 이미지를 CMD 만 바꿔 띄운다 — `/app/.venv/bin/python -m awslambdaric
app.entrypoints.sensor_archive.lambda_handler.handler`. 트리거는 EventBridge 일정 이벤트이고, 이벤트 내용은
보지 않는다. 호출 한 번이 `python -m app.entrypoints.sensor_archive` 한 번과 같은 일을 한다.

조립은 이 모듈이 처음 import 될 때(람다 init 단계) 한 번 한다. DB 에는 붙지 않는다(연결은 첫 호출 때 연다).
"""

from app.common.config import Settings
from app.common.logging import setup_logging
from app.entrypoints.sensor_archive.build import build

settings = Settings()
# 실행 환경이 사는 동안 켜 둔다. 람다는 stdout 을 CloudWatch 로 보낸다.
logging_handle = setup_logging(settings)
logging_handle.start()

if not settings.sensor_archive_bucket:
    raise RuntimeError("버킷 이름이 비어 있어 센서 보관 람다를 띄우지 않는다: TEMPIO_SENSOR_ARCHIVE_BUCKET")

usecase = build(settings)


def handler(event, context) -> dict:
    """청크를 처리하고 건수를 돌려준다. 남긴 청크가 있으면 호출을 실패로 올려 람다 오류로 알린다."""
    result = usecase.execute()
    if result.failed:
        reasons = "; ".join(
            f"{failure.chunk.start.isoformat()} {failure.reason}" for failure in result.failed
        )
        raise RuntimeError(f"센서 청크 {len(result.failed)}개를 지우지 못했다: {reasons}")
    return {"uploaded": len(result.uploaded), "dropped": len(result.dropped)}
