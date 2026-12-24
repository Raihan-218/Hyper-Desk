"""What matters once the app is on a server: logs, limits, costs and settings."""

import json
import logging
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.api.middleware import RequestLog
from app.config import Settings, get_settings
from app.drafting.process import process_ticket
from app.logs import JsonFormatter, TextFormatter, log_context
from app.models import (
    Direction,
    Draft,
    DraftStatus,
    Message,
    Run,
    RunStatus,
    Ticket,
    TicketStatus,
)
from app.security import create_access_token


def record(message="Hello", **extra):
    return logging.getLogger("test").makeRecord(
        "test", logging.INFO, "file.py", 1, message, (), None, extra=extra
    )


def test_a_json_line_has_the_ticket_and_the_extra_fields():
    with log_context(ticket_id="t1"):
        line = JsonFormatter().format(record("Two\nlines", tokens=5))
    assert "\n" not in line
    fields = json.loads(line)
    assert (fields["message"], fields["ticket_id"], fields["tokens"]) == ("Two\nlines", "t1", 5)
    assert fields["level"] == "INFO"
    # Afterwards, lines no longer belong to that ticket.
    assert "ticket_id" not in json.loads(JsonFormatter().format(record()))


def test_a_text_line_has_the_same_fields():
    with log_context(ticket_id="t1"):
        assert TextFormatter().format(record(tokens=5)).endswith("INFO Hello ticket_id=t1 tokens=5")


@pytest.fixture
def log(caplog):
    """Returns a function that reads our own JSON lines. The test client logs too."""
    caplog.set_level(logging.INFO)
    caplog.handler.setFormatter(JsonFormatter())

    def lines():
        entries = [json.loads(line) for line in caplog.text.splitlines()]
        return [entry for entry in entries if entry["logger"].startswith("app.")]

    return lines


def test_every_request_has_its_own_id_and_a_log_line(client, log):
    first = client.get("/search?q=my+private+question")
    second = client.get("/health")  # asked every few seconds, so it isn't logged
    assert first.headers["X-Request-ID"] != second.headers["X-Request-ID"]
    [line] = log()
    assert (line["message"], line["status"]) == ("GET /search", 401)
    assert line["request_id"] == first.headers["X-Request-ID"]
    assert "private" not in json.dumps(line)


def test_a_real_installation_has_no_demo_and_no_other_page_can_use_it(client):
    assert client.post("/demo").status_code == 404
    answer = client.get("/health", headers={"Origin": "https://evil.example.com"})
    assert "Access-Control-Allow-Origin" not in answer.headers


def test_a_crash_is_logged(log):
    app = FastAPI()
    app.add_middleware(RequestLog)

    @app.get("/crash")
    def crash():
        raise RuntimeError

    assert TestClient(app, raise_server_exceptions=False).get("/crash").status_code == 500
    [line] = log()
    assert (line["message"], line["status"]) == ("GET /crash", 500)


def test_a_huge_request_is_refused_before_the_login(client):
    assert client.post("/auth/login", content=b"x" * 1_000_001).status_code == 413
    files = {"file": ("big.md", b"x" * 5_400_000)}
    assert client.post("/documents", files=files).status_code == 413


@pytest.mark.parametrize(
    "given", ["postgres://u:p@h/db", "postgresql://u:p@h/db", "postgresql+psycopg://u:p@h/db"]
)
def test_a_database_url_from_a_hosting_provider_works(given):
    secret = "x" * 32
    settings = Settings(database_url=given, jwt_secret=secret, webhook_secret=secret)
    assert settings.database_url == "postgresql+psycopg://u:p@h/db"


@pytest.fixture
def add_run(session, user):
    """Save a ticket that the AI worked on, with or without a draft."""

    def add(status=RunStatus.done, draft=None, edited=None, hours_ago=1, **numbers):
        run = Run(
            workspace_id=user.workspace_id,
            status=status,
            model="fake",
            prompt_version="1",
            created_at=datetime.now(UTC) - timedelta(hours=hours_ago),
            **numbers,
        )
        if draft:
            run.draft = Draft(
                workspace_id=user.workspace_id, body="Hi", status=draft, edited_body=edited
            )
        ticket = Ticket(
            workspace_id=user.workspace_id,
            customer_email="priya@example.com",
            subject="S",
            runs=[run],
        )
        ticket.messages = [
            Message(
                workspace_id=user.workspace_id,
                direction=Direction.inbound,
                body="How long do I have?",
                provider_message_id=str(uuid.uuid4()),
            )
        ]
        session.add(ticket)
        session.commit()
        return ticket

    return add


def test_usage_counts_what_happened_to_the_drafts(client, user, outsider, add_run):
    cost = Decimal("0.0004")
    add_run(draft=DraftStatus.approved, input_tokens=900, output_tokens=100, duration_ms=4000)
    add_run(draft=DraftStatus.approved, edited="Hello", duration_ms=6000, cost_usd=cost)
    add_run(draft=DraftStatus.rejected, duration_ms=5000)
    add_run(draft=DraftStatus.pending)
    add_run()
    add_run(status=RunStatus.failed)
    add_run(draft=DraftStatus.approved, hours_ago=48, input_tokens=5)

    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    day, week, _ = client.get("/usage", headers=headers).json()["periods"]
    assert day == {
        "days": 1,
        "runs": 6,
        "approved": 1,
        "edited": 1,
        "rejected": 1,
        "waiting": 1,
        "handed_over": 1,
        "failed": 1,
        "tokens": 1000,
        "cost_usd": 0.0004,
        "ms": 5000,
    }
    assert (week["runs"], week["approved"], week["tokens"]) == (7, 2, 1005)

    headers = {"Authorization": f"Bearer {create_access_token(outsider.id)}"}
    empty = client.get("/usage", headers=headers).json()["periods"][0]
    assert (empty["runs"], empty["ms"]) == (0, None)


def test_the_daily_limit_hands_new_emails_to_a_person(session, add_run, monkeypatch):
    class NoModel:
        def ask(self, *_):
            raise AssertionError("The model must not be asked")

    monkeypatch.setattr(get_settings(), "daily_tokens", 1000)
    add_run(input_tokens=900, output_tokens=100)
    ticket = add_run(hours_ago=30)
    ticket.status = TicketStatus.new
    session.commit()
    process_ticket(session, ticket.id, NoModel())
    assert ticket.status == TicketStatus.needs_human
    assert ticket.handoff_reason == "The AI reached its limit for today."
