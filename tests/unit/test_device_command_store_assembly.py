"""진행 중 명령 저장소를 설정으로 고르는 조립 — 기본값은 Postgres, `valkey` 는 캐시 주소가 있어야 한다."""

import pytest
from sqlalchemy.orm import sessionmaker

from app.common.config import Settings
from app.core.adapters.outbound.cache.valkey_device_command_repository import ValkeyDeviceCommandRepository
from app.core.adapters.outbound.device_command_store import build_device_command_repository
from app.core.adapters.outbound.persistence.repositories.postgres_device_command_repository import (
    PostgresDeviceCommandRepository,
)

SESSIONS = sessionmaker()


def test_the_default_is_postgres() -> None:
    repo = build_device_command_repository(Settings(cache_url=""), SESSIONS)

    assert isinstance(repo, PostgresDeviceCommandRepository)


def test_postgres_ignores_the_cache_address() -> None:
    repo = build_device_command_repository(Settings(cache_url="redis://127.0.0.1:1/0"), SESSIONS)

    assert isinstance(repo, PostgresDeviceCommandRepository)


def test_valkey_with_an_address_connects_the_valkey_repository() -> None:
    settings = Settings(command_store="valkey", cache_url="redis://127.0.0.1:1/0")

    assert isinstance(build_device_command_repository(settings, SESSIONS), ValkeyDeviceCommandRepository)


def test_the_valkey_repository_gets_the_command_ttl() -> None:
    settings = Settings(command_store="valkey", cache_url="redis://127.0.0.1:1/0", command_ttl_seconds=45)

    repo = build_device_command_repository(settings, SESSIONS)

    assert repo.command_ttl.total_seconds() == 45


def test_valkey_without_an_address_fails_and_says_what_is_missing() -> None:
    with pytest.raises(RuntimeError, match="TEMPIO_CACHE_URL"):
        build_device_command_repository(Settings(command_store="valkey", cache_url=""), SESSIONS)


def test_an_unknown_value_fails_and_names_it() -> None:
    with pytest.raises(RuntimeError, match="TEMPIO_COMMAND_STORE.*mongo"):
        build_device_command_repository(Settings(command_store="mongo"), SESSIONS)


def test_the_watchdog_gets_the_drain_check_only_when_commands_live_in_valkey() -> None:
    from app.entrypoints.watchdog.build import build_router

    plain = build_router(Settings(), manual_command=object())
    cached = build_router(
        Settings(command_store="valkey", cache_url="redis://127.0.0.1:1/0"), manual_command=object()
    )

    assert plain.drain_settled_commands_usecase is None
    assert cached.drain_settled_commands_usecase is not None
