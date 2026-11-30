from logging.config import fileConfig

from alembic import context
from sqlalchemy import engine_from_config, pool

from app.common.config import Settings
from app.core.adapters.outbound.persistence.orm import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata


def _database_url() -> str:
    return Settings().database_url


# TimescaleDB 가 청크 · 압축 표를 넣어 두는 스키마. 모델에 없는 표라 비교에 넣으면
# autogenerate 가 청크를 지우는 마이그레이션을 만든다.
_TIMESCALEDB_SCHEMA_PREFIXES = ("_timescaledb", "timescaledb_")


def _include_name(name, type_, parent_names) -> bool:
    if type_ == "schema":
        return not (name or "").startswith(_TIMESCALEDB_SCHEMA_PREFIXES)
    return True


def run_migrations_offline() -> None:
    context.configure(
        url=_database_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        include_name=_include_name,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    configuration = config.get_section(config.config_ini_section, {})
    configuration["sqlalchemy.url"] = _database_url()
    connectable = engine_from_config(
        configuration,
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )

    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
            include_name=_include_name,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
