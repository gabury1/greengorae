"""와치독 람다의 시작점. 핸들러 경로는 `app.entrypoints.watchdog.lambda_handler.handler` 다.

같은 이미지를 CMD 만 바꿔 띄운다 — `/app/.venv/bin/python -m awslambdaric
app.entrypoints.watchdog.lambda_handler.handler`. 트리거는 와치독 큐이고, 안 나간 명령은 수동 명령 큐에
다시 넣는다. SQS 묶음이 아닌 이벤트는 바로 돌아간다.

조립은 이 모듈이 처음 import 될 때(람다 init 단계) 한 번 한다. DB 에는 붙지 않는다(엔진은 첫 쿼리 때 연결한다).
"""

from app.common.config import Settings
from app.common.logging import setup_logging
from app.common.tracing import setup_tracing
from app.core.adapters.outbound.queue.sqs_message_queue import SqsMessageQueue, make_sqs_client
from app.core.ports.contracts.watchdog_job import WatchdogJob
from app.entrypoints.sqs_lambda import SqsLambdaRunner
from app.entrypoints.watchdog.build import build_router

settings = Settings()
# 실행 환경이 사는 동안 켜 둔다. 람다는 stdout 을 CloudWatch 로 보낸다.
logging_handle = setup_logging(settings)
logging_handle.start()
# 꺼져 있으면(기본) 아무것도 안 한다. 엔진은 조립기가 만들 때 붙이므로 조립보다 먼저 켠다.
tracing_handle = setup_tracing(settings)

if not settings.manual_command_queue_url:
    raise RuntimeError("큐 URL 이 비어 있어 와치독 람다를 띄우지 않는다: TEMPIO_MANUAL_COMMAND_QUEUE_URL")

# 넣기만 한다(꺼내기는 이벤트 소스 매핑이 한다). 읽기 상한은 기본(짧게 실패)이다.
client = make_sqs_client(endpoint_url=settings.sqs_endpoint_url, region=settings.aws_region)
router = build_router(
    settings,
    manual_command=SqsMessageQueue(client=client, queue_url=settings.manual_command_queue_url),
)
runner = SqsLambdaRunner(parse=WatchdogJob.from_json, handle=router.handle, event_prefix="watchdog")


def handler(event, context) -> dict:
    """SQS 묶음이면 실패한 메시지만 `batchItemFailures` 로 돌려주고, 아니면 바로 돌아간다."""
    return runner(event, context)
