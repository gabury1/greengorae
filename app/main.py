import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.common.config import Settings              # TEMPIO_ env 설정
from app.common.container import build_app_container  # 앱 객체그래프(repo·publisher·usecase) 조립
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router

# app.* 로거를 stdout으로 흘려 docker logs에서 control 체인 추적이 보이게 한다.
# (uvicorn은 자기 로거만 설정하므로 app 로거는 basicConfig로 root 핸들러를 붙여야 출력됨)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger(__name__)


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
    control_task = asyncio.create_task(container.control_scheduler.run())
    logger.info("🚀 control task 기동 — 자동제어 스케줄러 시작")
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
