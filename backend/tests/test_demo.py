"""The public demo: every visitor gets a company of their own, and nothing is really sent."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.config import get_settings
from app.db import get_session
from app.demo import sandbox
from app.demo.mailbox import send_waiting
from app.main import create_app
from app.models import Chunk, Citation, OutboxEmail, OutboxStatus, Ticket, Workspace

PAGE = "https://demo.example.com"


@pytest.fixture
def client(session, monkeypatch):
    monkeypatch.setattr(get_settings(), "demo", True)
    monkeypatch.setattr(get_settings(), "web_origin", PAGE)
    app = create_app()
    app.dependency_overrides[get_session] = lambda: session
    # Without "with", so the loop that pretends to send emails doesn't start.
    return TestClient(app)


@pytest.fixture
def visit(client):
    """Open the demo like a new visitor. Returns a function that sends requests as this visitor."""

    def open_demo():
        response = client.post("/demo")
        assert response.status_code == 201
        headers = {"Authorization": f"Bearer {response.json()['access_token']}"}

        def request(method, path, **options):
            return client.request(method, path, headers=headers, **options)

        return request

    return open_demo


def tickets(visitor):
    return {ticket["subject"]: ticket for ticket in visitor("GET", "/tickets").json()}


def test_only_the_demo_page_can_use_the_api(client):
    def allowed(origin):
        asks = {"Origin": origin, "Access-Control-Request-Method": "POST"}
        asks["Access-Control-Request-Headers"] = "Authorization, Content-Type"
        answer = client.options("/drafts/1/approve", headers=asks)
        return answer.headers.get("Access-Control-Allow-Origin")

    assert allowed(PAGE) == PAGE
    assert allowed("https://evil.example.com") is None


def test_every_quote_is_in_the_passage_it_cites(visit, session):
    visit()
    quotes = session.execute(
        select(Citation.quote, Chunk.text, Citation.heading, Chunk.heading).outerjoin(Chunk)
    ).all()
    assert quotes
    assert all(quote in text and mine == theirs for quote, text, mine, theirs in quotes)


def test_visitors_cannot_see_each_other(visit):
    first, second = visit(), visit()
    ticket = tickets(first)["Return?"]
    draft = first("GET", f"/tickets/{ticket['id']}").json()["runs"][0]["draft"]
    assert first("POST", f"/drafts/{draft['id']}/reject", json={"reason": "No"}).status_code == 200
    assert second("GET", f"/tickets/{ticket['id']}").status_code == 404
    assert tickets(first)["Return?"]["status"] == "needs_human"
    assert tickets(second)["Return?"]["status"] == "needs_review"


def test_the_demo_has_no_uploads_no_search_and_no_incoming_emails(visit):
    visitor = visit()
    assert visitor("POST", "/documents", files={"file": ("a.md", b"# A\ntext")}).status_code == 404
    assert visitor("GET", "/search?q=refund").status_code == 404
    assert visitor("POST", "/webhooks/email", json={}).status_code == 404


def test_nobody_can_sign_in_with_a_password(client, visit):
    email = visit()("GET", "/auth/me").json()["email"]
    for password in ("!", "no account has this password"):
        login = {"email": email, "password": password}
        assert client.post("/auth/login", json=login).status_code == 401


def test_an_approved_reply_only_looks_sent(visit, session):
    visitor = visit()
    ticket = tickets(visitor)["Return?"]
    draft = visitor("GET", f"/tickets/{ticket['id']}").json()["runs"][0]["draft"]
    visitor("POST", f"/drafts/{draft['id']}/approve", json={"body": draft["body"]})
    send_waiting(session)
    assert visitor("GET", f"/tickets/{ticket['id']}").json()["status"] == "sent"


def test_real_companies_are_not_touched(visit, session, user):
    """Not even if somebody turns the demo on in a real installation by mistake."""
    visit()
    [ticket] = session.scalars(select(Ticket).where(Ticket.subject == "Return?")).all()
    session.get(Workspace, ticket.workspace_id).expires_at = None
    ticket.delivery = OutboxEmail(workspace_id=ticket.workspace_id, draft=ticket.runs[0].draft)
    session.commit()
    send_waiting(session)
    assert ticket.delivery.status == OutboxStatus.pending
    assert session.get(Workspace, user.workspace_id)


def test_old_sandboxes_are_deleted(visit, session, user):
    visit()
    session.scalars(select(Workspace).where(Workspace.expires_at.is_not(None))).one().expires_at = (
        datetime.now(UTC) - timedelta(minutes=1)
    )
    session.commit()
    visit()
    # The new sandbox and the company of a real user are left.
    assert session.scalar(select(func.count()).select_from(Workspace)) == 2
    assert session.scalar(select(func.count(Ticket.workspace_id.distinct()))) == 1


def test_a_script_cannot_fill_the_database(client, visit, monkeypatch):
    monkeypatch.setattr(sandbox, "MAX_PER_HOUR", 2)
    visit(), visit()
    assert client.post("/demo").status_code == 429
