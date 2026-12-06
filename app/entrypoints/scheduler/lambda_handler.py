"""스케줄러 람다의 시작점. 핸들러 경로는 `app.entrypoints.scheduler.lambda_handler.handler` 다.

같은 이미지를 CMD 만 바꿔 띄운다 — `/app/.venv/bin/python -m awslambdaric
app.entrypoints.scheduler.lambda_handler.handler`. 트리거는 계산 시작 신호 큐와 버킷 큐 둘이고, 두 큐의
메시지를 같은 라우터가 받는다(`ScheduleJob.from_json` 이 종류를 가른다). EventBridge 핑은 `hold_ms` 만큼 붙잡았다 돌아간다(`SqsLambdaRunner.hold_ping`).

조립은 이 모듈이 처음 import 될 때(람다 init 단계) 한 번 한다. 같은 실행 환경의 다음 호출부터는 엔진의
연결 풀 · SQS 클라이언트 · 라우터를 그대로 쓴다. init 단계는 10초 상한이 있어 여기서는 DB 에 붙지 않고
(엔진은 첫 쿼리 때 연결한다) 예측 모델도 올리지 않는다(첫 예측 때 늦게 로드한다, `forecast.py`).
"""

from app.common.config import Settings
from app.common.logging import setup_logging
from app.common.tracing import setup_tracing
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.ports.contracts.schedule_job import ScheduleJob
from app.entrypoints.scheduler.build import build_router
from app.entrypoints.sqs_lambda import SqsLambdaRunner

settings = Settings()
# 실행 환경이 사는 동안 켜 둔다. 람다는 stdout 을 CloudWatch 로 보낸다.
logging_handle = setup_logging(settings)
logging_handle.start()
# 꺼져 있으면(기본) 아무것도 안 한다. 엔진은 조립기가 만들 때 붙이므로 조립보다 먼저 켠다.
tracing_handle = setup_tracing(settings)

missing = [
    name
    for name, url in (
        ("TEMPIO_SCHEDULE_BUCKET_QUEUE_URL", settings.schedule_bucket_queue_url),
        ("TEMPIO_AUTO_COMMAND_QUEUE_URL", settings.auto_command_queue_url),
    )
    if not url
]
if missing:
    raise RuntimeError(f"큐 URL 이 비어 있어 스케줄러 람다를 띄우지 않는다: {', '.join(missing)}")

# 넣기만 한다(꺼내기는 이벤트 소스 매핑이 한다). 읽기 상한은 기본(짧게 실패)이다.
client = make_sqs_client(endpoint_url=settings.sqs_endpoint_url, region=settings.aws_region)
router = build_router(
    settings,
    schedule_bucket=SqsMessageQueue(client=client, queue_url=settings.schedule_bucket_queue_url),
    auto_command=SqsMessageQueue(client=client, queue_url=settings.auto_command_queue_url),
)
runner = SqsLambdaRunner(parse=ScheduleJob.from_json, handle=router.handle, event_prefix="schedule")


def handler(event, context) -> dict:
    """SQS 묶음이면 실패한 메시지만 `batchItemFailures` 로 돌려주고, 핑이면 `hold_ms` 만큼 붙잡았다 돌아간다."""
    return runner(event, context)
