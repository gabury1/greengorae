import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.common.container import build_app_container
from app.common.config import Settings
from app.core.adapters.inbound.api_v1_router import api_v1_router
from app.common.error.error_handler import register_error_handlers

logger = logging.getLogger(__name__)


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
    logger.info("MQTT connected: %s:%d", settings.mqtt_broker_host, settings.mqtt_broker_port)
    yield
    sub_task.cancel()
    try:
        await sub_task
    except asyncio.CancelledError:
        pass
    await container.publisher.disconnect()


app = FastAPI(title="Tempio API", lifespan=lifespan)
register_error_handlers(app)
app.include_router(api_v1_router)
