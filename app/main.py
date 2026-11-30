"""애플리케이션 부트스트랩 / 조립 지점(Composition Root)."""

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.common.config import Settings  # TEMPIO_ env 설정
from app.common.container import (
    AppContainer,
    build_app_container,
)  # 앱 객체그래프(repo·publisher·usecase) 조립
from app.common.error.error_handler import register_error_handlers
from app.common.logging import RequestIdMiddleware, setup_logging  # 관측 로깅 프로바이더
from app.common.tracing import TracingHandle, setup_tracing  # 관측 트레이스(기본 꺼짐)
from app.core.adapters.inbound.api_v1_router import api_v1_router

# 관측 로깅 셋업: 루트 로거에 stdout(envelope JSON) 항상 + 게이팅 통과 시 Loki 핸들러.
# 루트 핸들러 교체 방식이라 기존 logging.getLogger(__name__) 패턴은 그대로 동작한다.
# Loki QueueListener는 lifespan에서 start/stop한다(logging_handle).
# Settings를 여기서 한 번 만들어 setup_logging에 넘기고 lifespan에서 재사용한다(이중 인스턴스화 방지).
settings = Settings()  # TEMPIO_ env 로드 (module-level, setup보다 먼저 필요)
logging_handle = setup_logging(settings)
logger = logging.getLogger(__name__)


# 앱 수명주기 훅: 기동 시 셋업(yield 전) → 운영(yield) → 종료 정리(yield 후)
@asynccontextmanager
async def lifespan(app: FastAPI):
    # container를 try 밖에서 None으로 선언 — build_app_container() 자체가 raise하면
    # (또는 그 전에 logging_handle.start()가 raise하면) 바깥 finally가 아직 없는
    # container를 참조하지 않도록 None 체크의 근거가 된다.
    container: AppContainer | None = None
    # 꺼져 있으면 setup_tracing 이 None 을 돌려준다 — 종료 정리도 같은 None 체크로 건너뛴다.
    tracing: TracingHandle | None = None
    # start()까지 try 안으로 넣는다 — listener.start()가 raise해도(재호출 등)
    # finally가 반드시 listener/session을 정리해 누수·재기동 불능을 막는다.
    # start()는 멱등(LoggingHandle.start): 이미 기동됐으면 no-op이라 재호출도 안전.
    try:
        logging_handle.start()  # Loki push 백그라운드 스레드 기동(핸들러 없으면 no-op)
        container = build_app_container(settings)  # 객체그래프 조립 (module-level settings 재사용)
        app.state.container = container  # 라우터·task가 꺼내쓰게 보관
        # 엔진이 컨테이너 안에서 만들어지므로 조립 직후에 붙인다. 아래 MQTT·틱 task 보다 먼저라
        # 그 task 들의 asyncio 계측도 여기서부터 걸린다.
        tracing = setup_tracing(settings, app, container.engine)

        # 앱 안 MQTT(`app_mqtt_enabled`)를 끄면 브로커를 보지 않는다 — 보고는 수신 워커가 받고 명령은
        # 제어 워커가 보낸다. 그때는 브로커가 없어도 앱이 뜬다.
        sub_task: asyncio.Task | None = None
        if settings.app_mqtt_enabled and container.publisher is not None and container.subscriber is not None:
            # MQTT 브로커 연결 — 최대 10회 재시도(2초 간격). 다 실패하면 기동 자체 중단.
            # WHY 기동 중단: 브로커 없이 뜨면 센서 수신·IR 발행이 조용히 죽은 채 서비스가 정상인 척함 → fail-fast.
            for attempt in range(10):
                try:
                    await container.publisher.connect()
                    break
                except Exception as e:
                    logger.warning("MQTT connect attempt %d/10 failed: %s", attempt + 1, e)
                    await asyncio.sleep(2)
            else:
                # for-else: break 없이 10회 소진(전부 실패)했을 때만 실행 → 기동 abort.
                logger.error(
                    "MQTT 기동 실패 — 10회 재시도 소진",
                    extra={
                        "_obs": {
                            "event": "mqtt_startup_failed",
                            "log_group": "system",
                            "payload": {
                                "attempts": 10,
                                "broker_host": settings.mqtt_broker_host,
                                "broker_port": settings.mqtt_broker_port,
                            },
                        }
                    },
                )
                raise RuntimeError("Failed to connect to MQTT broker after 10 attempts")

            # 백그라운드 task 기동: MQTT 구독(센서/ACK 수신)
            #   이 task는 lifespan 컨텍스트에서 생성되므로 request_id contextvar가 None이다
            #   (라우터 핸들러 안에서 create_task하면 request_id가 누출될 수 있음 — 그건 피할 것).
            sub_task = asyncio.create_task(container.subscriber.run())
        # 존 시간표 틱. 2026-07-14 에 없앤 자동제어 스케줄러와 **같은 자리이지 같은
        # 물건이 아니다** — 그때 지운 것은 센서를 읽어 스스로 판단하던 루프이고, 이것은
        # 경계마다 계산 시작 신호를 넣는 타이머다.
        # `embedded_tick_scheduler` 는 배치 플래그이지 자동 끄기가 아니다. 운영에서 EventBridge 가
        # 신호를 넣기 시작하면 끈다. 자동을 끄는 창구는 env 가 아니라 `zone_operation_modes`(존별
        # AUTO/MANUAL)다.
        tick_task = container.zone_schedule_tick.start(enabled=settings.embedded_tick_scheduler)
        # 와치독 틱. 같은 플래그로 뜨고 꺼진다 — 운영에서 EventBridge 가 점검도 넣기 시작하면 끈다.
        watchdog_task = container.watchdog_tick.start(enabled=settings.embedded_tick_scheduler)

        def _on_task_done(task: asyncio.Task, *, name: str) -> None:
            # 관측 전용: 취소가 아닌 조기 종료(정상/예외)면 시스템 크리티컬로 기록.
            # WHY: subscriber가 조용히 죽으면 센서/ACK 수신이 끊긴 채 앱은 살아있음 → 로그로 반드시 드러내야 함.
            if task.cancelled():
                return  # 우리가 건 종료 정리(cancel)는 정상 → 무시
            exc = task.exception()
            if exc is not None:
                logger.error(
                    "백그라운드 task 조기 종료",
                    extra={
                        "_obs": {
                            "event": "background_task_died",
                            "log_group": "system",
                            "payload": {
                                "task_name": name,
                                "error_type": type(exc).__name__,
                            },
                        }
                    },
                )
            else:
                logger.info(
                    "백그라운드 task 정상 종료",
                    extra={
                        "_obs": {
                            "event": "background_task_exited",
                            "log_group": "system",
                            "payload": {
                                "task_name": name,
                            },
                        }
                    },
                )

        if sub_task is not None:
            sub_task.add_done_callback(lambda t: _on_task_done(t, name="subscriber"))
        if tick_task is not None:
            tick_task.add_done_callback(lambda t: _on_task_done(t, name="zone_schedule_tick"))
        if watchdog_task is not None:
            watchdog_task.add_done_callback(lambda t: _on_task_done(t, name="watchdog_tick"))
        if sub_task is not None:
            logger.info(
                "MQTT connected: %s:%d",
                settings.mqtt_broker_host,
                settings.mqtt_broker_port,
            )
        try:
            yield  # ← 여기서 앱이 실제 요청 처리 (운영 구간)
        finally:
            # --- 종료 정리 --- (기동 역순: task 먼저 멈추고, MQTT 연결을 닫고, 마지막으로 DB 엔진을 정리)
            # 기동 역순 — 나중에 띄운 틱을 먼저 세운다.
            if watchdog_task is not None:
                watchdog_task.cancel()  # 와치독 틱 중단 요청
                try:
                    await watchdog_task  # 취소 완료 대기
                except asyncio.CancelledError:
                    pass  # 정상 취소 — 무시
            if tick_task is not None:
                tick_task.cancel()  # 시간표 틱 중단 요청
                try:
                    await tick_task  # 취소 완료 대기
                except asyncio.CancelledError:
                    pass  # 정상 취소 — 무시
            if sub_task is not None:
                sub_task.cancel()  # 구독 task 중단 요청
                try:
                    await sub_task  # 취소 완료 대기
                except asyncio.CancelledError:
                    pass  # 정상 취소 — 무시
                await container.publisher.disconnect()  # MQTT 연결 닫기
            # engine은 build_app_container() 안에서 publisher/subscriber보다 먼저
            # create_engine()으로 만들어졌다 — 기동 역순 규율대로 가장 나중에 정리한다.
            # dispose()는 멱등이라, 기동 실패 abort 경로의 바깥 finally와 겹쳐도 안전하다.
            container.engine.dispose()
    finally:
        # 트레이스는 조립 뒤에 켰으니 기동 역순으로 컨테이너·로깅보다 먼저 닫는다. 위 안쪽
        # 종료 정리(task 취소·MQTT 해제) 중에 생긴 스팬까지 여기서 내보낸다.
        if tracing is not None:
            tracing.shutdown()
        # 바깥 try/finally: connect 재시도 실패로 raise돼도 로깅 자원은 항상 회수(멱등 stop).
        # container는 build_app_container() 성공 이후에만 채워진다 — 그 뒤 MQTT 연결
        # 재시도가 소진돼 raise되는 abort 경로(위 for-else)는 위 inner try/finally를
        # 거치지 않고 바로 여기로 오므로, 이미 만들어진 엔진 커넥션 풀을 여기서 회수하지
        # 않으면 재시작 루프마다 풀이 누적된다(선행 결함 아님 — 엔진이 저장소 소유였던
        # 시절엔 컨테이너가 엔진 수명을 지지 않았고, 이제 컨테이너 소유가 되며 이 자리가
        # 필요해졌다). dispose()는 멱등이라 정상 종료 경로와 겹쳐 두 번 불려도 안전하다.
        if container is not None:
            container.engine.dispose()
        logging_handle.stop()  # Loki 큐 flush 후 listener 정지 + 세션 close(graceful)


# FastAPI 앱 생성 + lifespan 연결 + 미들웨어·에러핸들러·라우터 등록
app = FastAPI(title="Tempio API", lifespan=lifespan)
app.add_middleware(RequestIdMiddleware)  # 요청마다 request_id 발급 → 로그 envelope에 병합
register_error_handlers(app)
app.include_router(api_v1_router)
