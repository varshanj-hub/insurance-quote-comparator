"""Alembic environment: same metadata as the application, URL from settings."""

from __future__ import annotations

from logging.config import fileConfig

from alembic import context

from quote_comparator.adapters.db import alembic_include_name as include_name
from quote_comparator.adapters.db import make_engine, metadata
from quote_comparator.settings import get_settings

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)


def run_migrations_offline() -> None:
    context.configure(
        url=get_settings().db_url, target_metadata=metadata, literal_binds=True, include_name=include_name
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(get_settings().db_url)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=metadata, include_name=include_name)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
