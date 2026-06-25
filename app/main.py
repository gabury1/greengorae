import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.common.config import Settings
from app.common.container import build_app_container
from app.common.error.error_handler import register_error_handlers
from app.core.adapters.inbound.api_v1_router import api_v1_router

logger = logging.getLogger(__name__)


async def _control_loop(app: FastAPI, settings: Settings) -> None:
    container = app.state.container
    while True:
        try:
            summaries = container.repo.list_dashboard_store_summaries()
            for summary in summaries:
                try:
                    result = await container.auto_control_usecase.run_cycle(
                        store_id=str(summary.id),
                        ambient_temperature=settings.control_ambient_fallback,
                    )
                    logger.info("control cycle store=%s -> %s", summary.id, result.status)
                except Exception:
                    logger.exception("control cycle 실패 store=%s", summary.id)
        except Exception:
            logger.exception("control loop 반복 실패")
        await asyncio.sleep(settings.control_interval_seconds)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()
    container = build_app_container(settings)
    app.state.container = container

    for attempt in range(10):
        try:
            await container.publisher.connect()
            break
        except Exception as e:
            logger.warning("MQTT connect attempt %d/10 failed: %s", attempt + 1, e)
            await asyncio.sleep(2)
    else:
        raise RuntimeError("Failed to connect to MQTT broker after 10 attempts")

    sub_task = asyncio.create_task(container.subscriber.run())
    control_task = asyncio.create_task(_control_loop(app, settings))
    logger.info("MQTT connected: %s:%d", settings.mqtt_broker_host, settings.mqtt_broker_port)
    yield
    control_task.cancel()
    sub_task.cancel()
    for task in (control_task, sub_task):
        try:
            await task
        except asyncio.CancelledError:
            pass
    await container.publisher.disconnect()


app = FastAPI(title="Tempio API", lifespan=lifespan)
register_error_handlers(app)
app.include_router(api_v1_router)
