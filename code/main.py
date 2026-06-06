import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI

from common.config import Settings
from core.domain.services import SensorService
from core.adapters.outbound.postgres_repo import PostgresRepository
from core.adapters.outbound.mqtt_publisher import MqttPublisher
from core.adapters.inbound.mqtt_subscriber import MqttSubscriber
from core.adapters.inbound.http_routes import router
from core.adapters.inbound.device_routes import router as device_router
from common.error.error_handler import register_error_handlers

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = Settings()

    repo = PostgresRepository(settings.database_url)
    repo.verify_ready()
    publisher = MqttPublisher(settings.mqtt_broker_host, settings.mqtt_broker_port)
    subscriber = MqttSubscriber(settings.mqtt_broker_host, settings.mqtt_broker_port)
    service = SensorService(repo=repo, publisher=publisher)

    subscriber.on_report(service.process_report)
    subscriber.on_ack(service.process_ack)

    app.state.service = service
    app.state.api_key = settings.api_key or None

    for attempt in range(10):
        try:
            await publisher.connect()
            break
        except Exception as e:
            logger.warning("MQTT connect attempt %d/10 failed: %s", attempt + 1, e)
            await asyncio.sleep(2)
    else:
        raise RuntimeError("Failed to connect to MQTT broker after 10 attempts")

    sub_task = asyncio.create_task(subscriber.run())
    logger.info("MQTT connected: %s:%d", settings.mqtt_broker_host, settings.mqtt_broker_port)
    yield
    sub_task.cancel()
    try:
        await sub_task
    except asyncio.CancelledError:
        pass
    await publisher.disconnect()


app = FastAPI(title="Tempio API", lifespan=lifespan)
register_error_handlers(app)
app.include_router(router)
app.include_router(device_router)
