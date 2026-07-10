import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.common.config import Settings              # TEMPIO_ env 설정
from app.common.container import build_app_container  # 앱 객체그래프(repo·publisher·usecase) 조립
from app.common.error.error_handler import register_error_handlers
from app.common.logging import RequestIdMiddleware, setup_logging  # 관측 로깅 프로바이더
from app.core.adapters.inbound.api_v1_router import api_v1_router

# 관측 로깅 셋업: 루트 로거에 stdout(envelope JSON) 항상 + 게이팅 통과 시 Loki 핸들러.
# 루트 핸들러 교체 방식이라 기존 logging.getLogger(__name__) 패턴은 그대로 동작한다.
# Loki QueueListener는 lifespan에서 start/stop한다(logging_handle).
# Settings를 여기서 한 번 만들어 setup_logging에 넘기고 lifespan에서 재사용한다(이중 인스턴스화 방지).
settings = Settings()                             # TEMPIO_ env 로드 (module-level, setup보다 먼저 필요)
logging_handle = setup_logging(settings)
logger = logging.getLogger(__name__)


# 앱 수명주기 훅: 기동 시 셋업(yield 전) → 운영(yield) → 종료 정리(yield 후)
@asynccontextmanager
async def lifespan(app: FastAPI):
    # start()까지 try 안으로 넣는다 — listener.start()가 raise해도(재호출 등)
    # finally가 반드시 listener/session을 정리해 누수·재기동 불능을 막는다.
    # start()는 멱등(LoggingHandle.start): 이미 기동됐으면 no-op이라 재호출도 안전.
    try:
        logging_handle.start()                        # Loki push 백그라운드 스레드 기동(핸들러 없으면 no-op)
        container = build_app_container(settings)     # 객체그래프 조립 (module-level settings 재사용)
        app.state.container = container               # 라우터·task가 꺼내쓰게 보관

        # MQTT 브로커 연결 — 최대 10회 재시도(2초 간격). 다 실패하면 기동 자체 중단.
        for attempt in range(10):
            try:
                await container.publisher.connect()
                break
            except Exception as e:
                logger.warning("MQTT connect attempt %d/10 failed: %s", attempt + 1, e)
                await asyncio.sleep(2)
        else:
            logger.error("MQTT 기동 실패 — 10회 재시도 소진", extra={"_obs": {
                "event": "mqtt_startup_failed", "log_group": "system",
                "payload": {
                    "attempts": 10,
                    "broker_host": settings.mqtt_broker_host,
                    "broker_port": settings.mqtt_broker_port,
                },
            }})
            raise RuntimeError("Failed to connect to MQTT broker after 10 attempts")

        # 백그라운드 task 기동: MQTT 구독(센서/ACK 수신)
        #   ★ 자동제어 스케줄러(control_scheduler)는 TEMPIO_RULE_CONTROL_ENABLED로 게이트.
        #     기본 False — flag OFF 배포 → shadow(RULE_CONTROL_SHADOW=true) → canary 순서
        #     (스펙 §13). allowlist(TEMPIO_CONTROL_STORE_ALLOWLIST)로 파일럿 매장만 제어.
        #   ★ 이 task는 lifespan 컨텍스트에서 생성되므로 request_id contextvar가 None이다
        #     (라우터 핸들러 안에서 create_task하면 request_id가 누출될 수 있음 — 그건 피할 것).
        sub_task = asyncio.create_task(container.subscriber.run())
        control_task: asyncio.Task | None = None
        if settings.rule_control_enabled:
            control_task = asyncio.create_task(container.control_scheduler.run())
            logger.info(
                "🧭 rule control scheduler 기동 (shadow=%s, allowlist=%s)",
                settings.rule_control_shadow, settings.control_store_allowlist_ids,
            )

        def _on_task_done(task: asyncio.Task, *, name: str) -> None:
            # 관측 전용: 취소가 아닌 조기 종료(정상/예외)면 시스템 크리티컬로 기록.
            if task.cancelled():
                return
            exc = task.exception()
            if exc is not None:
                logger.error("백그라운드 task 조기 종료", extra={"_obs": {
                    "event": "background_task_died", "log_group": "system",
                    "payload": {
                        "task_name": name,
                        "error_type": type(exc).__name__,
                    },
                }})
            else:
                logger.info("백그라운드 task 정상 종료", extra={"_obs": {
                    "event": "background_task_exited", "log_group": "system",
                    "payload": {
                        "task_name": name,
                    },
                }})

        sub_task.add_done_callback(lambda t: _on_task_done(t, name="subscriber"))
        if control_task is not None:
            control_task.add_done_callback(lambda t: _on_task_done(t, name="control_scheduler"))
        logger.info("MQTT connected: %s:%d", settings.mqtt_broker_host, settings.mqtt_broker_port)
        try:
            yield                                     # ← 여기서 앱이 실제 요청 처리 (운영 구간)
        finally:
            # --- 종료 정리 ---
            sub_task.cancel()                         # 구독 task 중단 요청
            if control_task is not None:
                control_task.cancel()
            try:
                await sub_task                        # 취소 완료 대기
            except asyncio.CancelledError:
                pass                                  # 정상 취소 — 무시
            if control_task is not None:
                try:
                    await control_task
                except asyncio.CancelledError:
                    pass
            await container.publisher.disconnect()    # MQTT 연결 닫기
    finally:
        logging_handle.stop()                         # Loki 큐 flush 후 listener 정지 + 세션 close(graceful)


# FastAPI 앱 생성 + lifespan 연결 + 미들웨어·에러핸들러·라우터 등록
app = FastAPI(title="Tempio API", lifespan=lifespan)
app.add_middleware(RequestIdMiddleware)           # 요청마다 request_id 발급 → 로그 envelope에 병합
register_error_handlers(app)
app.include_router(api_v1_router)
