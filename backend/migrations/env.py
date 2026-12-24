from logging.config import fileConfig

from alembic import context

from app.db import get_engine
from app.models import Base

if context.config.config_file_name:
    fileConfig(context.config.config_file_name, disable_existing_loggers=False)


def run_migrations() -> None:
    # Tests pass in their own connection. Everything else uses DATABASE_URL.
    connection = context.config.attributes.get("connection")
    if connection is not None:
        migrate(connection)
        return
    with get_engine().connect() as connection:
        migrate(connection)


def migrate(connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


run_migrations()
