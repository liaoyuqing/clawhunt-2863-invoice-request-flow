"""Alembic environment. The database URL comes from the environment only."""

from __future__ import annotations

import os
from logging.config import fileConfig

from alembic import context
from sqlalchemy import create_engine, pool

from app.models import Base

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

target_metadata = Base.metadata
MANAGED_SCHEMA = "fin2863"


def include_name(name, type_, parent_names):
    """Restrict autogenerate to this delivery's own schema.

    The test server is shared, so every reflection must be filtered by schema or
    autogenerate tries to reflect unrelated tables that only exist there.
    """
    if type_ == "schema":
        return name == MANAGED_SCHEMA
    schema = parent_names.get("schema_name")
    if schema is not None and schema != MANAGED_SCHEMA:
        return False
    return True


def _url() -> str:
    url = os.environ.get("FIN_DB_URL")
    if not url:
        raise RuntimeError("FIN_DB_URL is not set; export it before running alembic")
    return url


def run_migrations_offline() -> None:
    context.configure(
        url=_url(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        include_schemas=True,
        version_table_schema="fin2863",
        include_name=include_name,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_url(), poolclass=pool.NullPool, future=True)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            include_schemas=True,
            version_table_schema="fin2863",
            include_name=include_name,
            compare_type=True,
        )
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
