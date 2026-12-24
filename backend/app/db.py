from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import Session

from app.config import get_settings


@lru_cache
def get_engine() -> Engine:
    return create_engine(
        get_settings().database_url,
        # Replaces connections that died, for example after a database restart.
        pool_pre_ping=True,
        # A database error would otherwise copy the customer's text into the log.
        hide_parameters=True,
    )


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session
