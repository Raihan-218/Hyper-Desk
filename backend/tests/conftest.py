"""Tests run against a real PostgreSQL, in their own database named <database>_test.

Each test runs inside a transaction that is rolled back, so tests never affect each other.
"""

import re
import zlib
from collections.abc import Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.config import get_settings
from app.create_user import create_user
from app.db import get_session
from app.main import app
from app.models import EMBEDDING_DIMENSIONS, Role, User
from app.retrieval import embedding

PASSWORD = "correct horse battery"


def fake_embedding(text: str) -> list[float]:
    """Count the words into slots. Texts that share words get similar vectors.

    This keeps the tests fast and free of downloads. evals/retrieval.py measures the real model.
    """
    vector = [0.01] * EMBEDDING_DIMENSIONS
    for word in re.findall(r"\w+", text.lower()):
        vector[zlib.crc32(word.encode()) % EMBEDDING_DIMENSIONS] += 1
    return vector


@pytest.fixture(autouse=True)
def fake_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(embedding, "embed_query", fake_embedding)
    monkeypatch.setattr(
        embedding, "embed_passages", lambda texts: [fake_embedding(t) for t in texts]
    )


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    main_url = make_url(get_settings().database_url)
    name = f"{main_url.database}_test"
    server = create_engine(main_url, isolation_level="AUTOCOMMIT")
    with server.connect() as connection:
        connection.execute(text(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)'))
        connection.execute(text(f'CREATE DATABASE "{name}"'))
    server.dispose()

    engine = create_engine(main_url.set(database=name))
    config = Config(Path(__file__).parents[1] / "alembic.ini")
    with engine.connect() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "head")
        connection.commit()
    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            yield session
        transaction.rollback()


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    app.dependency_overrides[get_session] = lambda: session
    with TestClient(app) as client:
        yield client
    app.dependency_overrides.clear()


@pytest.fixture
def user(session: Session) -> User:
    return create_user(session, "Acme", "Agent@Example.com", PASSWORD, Role.agent)


@pytest.fixture
def admin(session: Session) -> User:
    return create_user(session, "Acme", "admin@example.com", PASSWORD, Role.admin)


@pytest.fixture
def outsider(session: Session) -> User:
    """An admin of a different company."""
    return create_user(session, "Other Ltd", "admin@other.example.com", PASSWORD, Role.admin)
