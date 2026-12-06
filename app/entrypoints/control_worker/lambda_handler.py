"""제어 워커 람다의 시작점. 핸들러 경로는 `app.entrypoints.control_worker.lambda_handler.handler` 다.

같은 이미지를 CMD 만 바꿔 띄운다 — `/app/.venv/bin/python -m awslambdaric
app.entrypoints.control_worker.lambda_handler.handler`. 트리거는 수동 명령 큐와 자동 명령 큐 둘이고, 두
큐의 메시지를 같은 라우터가 받는다(`ControlJob.from_json` 이 종류를 가른다). SQS 묶음이 아닌 이벤트는
바로 돌아가고, 핑은 `hold_ms` 만큼 붙잡았다 돌아간다(`SqsLambdaRunner.hold_ping`).

조립은 이 모듈이 처음 import 될 때(람다 init 단계) 한 번 한다. init 에서는 DB 에도 브로커에도 붙지 않는다
— 엔진은 첫 쿼리 때, MQTT 발행기는 첫 발행 때 연결한다(`MqttPublisher` 는 연결이 없거나 끊겼으면 붙고
한 번 다시 보낸다). 연결은 runner 의 이벤트 루프에 묶여 같은 실행 환경의 다음 호출이 그대로 쓴다.
"""

from app.common.config import Settings
from app.common.logging import setup_logging
from app.common.tracing import setup_tracing
from app.core.adapters.outbound.messaging.mqtt_publisher import MqttPublisher
from app.core.ports.contracts.control_job import ControlJob
from app.entrypoints.control_worker.build import build_router
from app.entrypoints.sqs_lambda import SqsLambdaRunner

settings = Settings()
# 실행 환경이 사는 동안 켜 둔다. 람다는 stdout 을 CloudWatch 로 보낸다.
logging_handle = setup_logging(settings)
logging_handle.start()
# 꺼져 있으면(기본) 아무것도 안 한다. 엔진은 조립기가 만들 때 붙이므로 조립보다 먼저 켠다.
tracing_handle = setup_tracing(settings)

publisher = MqttPublisher(settings.mqtt_broker_host, settings.mqtt_broker_port)
router = build_router(settings, publisher=publisher)
runner = SqsLambdaRunner(parse=ControlJob.from_json, handle=router.handle, event_prefix="control")


def handler(event, context) -> dict:
    """SQS 묶음이면 실패한 메시지만 `batchItemFailures` 로 돌려주고, 핑이면 `hold_ms` 만큼 붙잡았다 돌아간다."""
    return runner(event, context)
