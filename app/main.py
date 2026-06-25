import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.common.config import Settings              # TEMPIO_ env 설정
from app.common.container import build_app_container  # 앱 객체그래프(repo·publisher·usecase) 조립
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router

logger = logging.getLogger(__name__)


# ★자동제어 루프 — 5분마다 전 매장 1사이클 돌리는 백그라운드 task.
#   ⚠️ 빚: 이 오케스트레이션(매장순회·주기)이 entrypoint(main.py)에 박힘.
#         application 레이어(control_scheduler)로 빼는 게 맞음. + 전매장 무필터(파일럿 스코핑 필요).
async def _control_loop(app: FastAPI, settings: Settings) -> None:
    container = app.state.container               # 조립된 객체그래프(=DI 컨테이너)
    while True:                                   # 서버 살아있는 동안 무한 반복
        try:
            # 이 서버가 아는 전 매장 목록 (★필터 없음 — 모든 매장 제어 대상)
            summaries = container.repo.list_dashboard_store_summaries()
            for summary in summaries:             # 매장마다 순차로 1사이클
                try:
                    # 매장 1개 자동제어 1바퀴 (센서→decide→IR→상태저장)
                    result = await container.auto_control_usecase.run_cycle(
                        store_id=str(summary.id),
                        ambient_temperature=settings.control_ambient_fallback,  # ★외기 하드코딩(Phase2서 실날씨)
                    )
                    logger.info("control cycle store=%s -> %s", summary.id, result.status)
                except Exception:
                    # 한 매장 사이클 터져도 다음 매장 계속 (격리)
                    logger.exception("control cycle 실패 store=%s", summary.id)
        except Exception:
            # 매장목록 조회 등 반복 자체가 터져도 루프 안 죽임
            logger.exception("control loop 반복 실패")
        await asyncio.sleep(settings.control_interval_seconds)  # 다음 사이클까지 대기(=5분)


# 앱 수명주기 훅: 기동 시 셋업(yield 전) → 운영(yield) → 종료 정리(yield 후)
@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()                         # env 로드
    container = build_app_container(settings)     # 객체그래프 조립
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
        raise RuntimeError("Failed to connect to MQTT broker after 10 attempts")

    # 백그라운드 task 2개 기동: ①MQTT 구독(센서/ACK 수신) ②자동제어 루프
    #   ★ control_task가 여기서 뜸 = 머지+서버기동 즉시 전매장 제어 시작 (파일럿 게이트 필요 지점)
    sub_task = asyncio.create_task(container.subscriber.run())
    control_task = asyncio.create_task(_control_loop(app, settings))
    logger.info("MQTT connected: %s:%d", settings.mqtt_broker_host, settings.mqtt_broker_port)
    yield                                         # ← 여기서 앱이 실제 요청 처리 (운영 구간)
    # --- 종료 정리 ---
    control_task.cancel()                         # 자동제어 루프 중단 요청
    sub_task.cancel()                             # 구독 task 중단 요청
    for task in (control_task, sub_task):
        try:
            await task                            # 취소 완료 대기
        except asyncio.CancelledError:
            pass                                  # 정상 취소 — 무시
    await container.publisher.disconnect()        # MQTT 연결 닫기


# FastAPI 앱 생성 + lifespan 연결 + 에러핸들러·라우터 등록
app = FastAPI(title="Tempio API", lifespan=lifespan)
register_error_handlers(app)
app.include_router(api_v1_router)
