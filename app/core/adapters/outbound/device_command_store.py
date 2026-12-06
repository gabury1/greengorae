"""진행 중 기기 명령 저장소를 설정으로 고르는 조립 함수. 조립기를 거치지 않는 워커도 쓴다."""

from sqlalchemy.orm import Session, sessionmaker

from app.common.config import Settings
from app.core.adapters.outbound.cache.valkey_device_command_repository import ValkeyDeviceCommandRepository
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)
from app.core.ports.repositories.device_command_repository import DeviceCommandRepository


def build_device_command_repository(
    settings: Settings, session_factory: sessionmaker[Session]
) -> DeviceCommandRepository:
    """`command_store` 설정에 맞는 진행 중 명령 저장소를 만든다. Valkey 는 만들 때 접속하지 않는다.

    Args:
        settings: 프로세스 설정.
        session_factory: Postgres 저장소가 쓰는 세션 공장.
    Returns:
        `postgres` 면 Postgres 구현, `valkey` 면 Valkey 구현.
    Raises:
        RuntimeError: 모르는 값이거나, `valkey` 인데 `cache_url` 이 비어 있을 때.
    """
    if settings.command_store == "postgres":
        return PostgresDeviceCommandRepository(
            session_factory, command_ttl_seconds=settings.command_ttl_seconds
        )
    if settings.command_store == "valkey":
        if not settings.cache_url:
            raise RuntimeError(
                "진행 중 명령을 Valkey 에 두려면 캐시 주소가 필요하다: TEMPIO_CACHE_URL (TEMPIO_COMMAND_STORE=valkey)"
            )
        return ValkeyDeviceCommandRepository.from_url(
            settings.cache_url, command_ttl_seconds=settings.command_ttl_seconds
        )
    raise RuntimeError(
        f"모르는 명령 저장소 설정이다: TEMPIO_COMMAND_STORE={settings.command_store!r} (postgres 또는 valkey)"
    )
