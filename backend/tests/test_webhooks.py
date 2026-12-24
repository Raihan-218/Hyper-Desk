import pytest
from kombu.exceptions import OperationalError
from sqlalchemy import func, select

from app.config import get_settings
from app.drafting import recover
from app.models import Message, Ticket, TicketStatus
from app.security import create_access_token

EMAIL = {
    "message_id": "<1@mail.example.com>",
    "from": "Priya@Example.com",
    "to": "Help@Acme.example.com",
    "subject": "Return",
    "text": "How long do I have to send it back?",
}


@pytest.fixture(autouse=True)
def queue(monkeypatch):
    """The ticket IDs that would have gone to Redis."""
    queued = []
    monkeypatch.setattr(recover, "enqueue_ticket", queued.append)
    return queued


@pytest.fixture(autouse=True)
def inboxes(session, admin, outsider):
    admin.workspace.support_email = "help@acme.example.com"
    outsider.workspace.support_email = "help@other.example.com"
    session.commit()


def send(client, secret=None, **changes):
    headers = {"X-Webhook-Secret": get_settings().webhook_secret if secret is None else secret}
    return client.post("/webhooks/email", json={**EMAIL, **changes}, headers=headers)


def tickets(client, user, path="", **params):
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    return client.get(f"/tickets{path}", headers=headers, params=params)


def count(session, table):
    return session.scalar(select(func.count()).select_from(table))


def test_an_email_becomes_a_queued_ticket(client, admin, queue):
    response = send(client)
    assert response.status_code == 202
    ticket_id = response.json()["ticket_id"]
    assert [str(queued) for queued in queue] == [ticket_id]

    body = tickets(client, admin, f"/{ticket_id}").json()
    assert (body["customer_email"], body["subject"]) == ("priya@example.com", "Return")
    assert (body["status"], body["category"], body["runs"]) == ("new", None, [])
    assert [(m["direction"], m["body"]) for m in body["messages"]] == [("inbound", EMAIL["text"])]


def test_the_same_webhook_twice_creates_one_ticket(client, session):
    first, second = send(client), send(client)
    assert second.status_code == 202
    assert first.json() == second.json()
    assert count(session, Ticket) == count(session, Message) == 1


def test_a_repeated_webhook_does_not_restart_a_ticket(client, session, queue):
    send(client)
    session.scalars(select(Ticket)).one().status = TicketStatus.needs_review
    session.commit()
    assert send(client).json()["status"] == "needs_review"
    assert len(queue) == 1


def test_an_email_survives_a_broken_queue(client, session, queue, monkeypatch):
    def broken(ticket_id):
        raise OperationalError("Redis is down")

    with monkeypatch.context() as patch:
        patch.setattr(recover, "enqueue_ticket", broken)
        assert send(client).status_code == 503
    # The provider sends it again when it gets a 503.
    assert send(client).status_code == 202
    assert count(session, Ticket) == len(queue) == 1


@pytest.mark.parametrize("secret", ["", "wrong", "é"])
def test_the_secret_is_required(client, session, secret):
    assert send(client, secret=secret.encode()).status_code == 401
    assert client.post("/webhooks/email", json=EMAIL).status_code == 401
    assert count(session, Ticket) == 0


def test_the_address_decides_which_company_gets_the_email(client, admin, outsider):
    # Message IDs only have to be unique inside one company.
    ours, theirs = send(client), send(client, to="help@other.example.com")
    assert [t["id"] for t in tickets(client, admin).json()] == [ours.json()["ticket_id"]]
    assert [t["id"] for t in tickets(client, outsider).json()] == [theirs.json()["ticket_id"]]
    assert tickets(client, outsider, f"/{ours.json()['ticket_id']}").status_code == 404
    assert send(client, to="nobody@acme.example.com").status_code == 404


def test_tickets_need_a_login_and_can_be_filtered(client, admin):
    assert client.get("/tickets").status_code == 401
    send(client)
    assert len(tickets(client, admin, status="new").json()) == 1
    assert tickets(client, admin, status="sent").json() == []
    assert tickets(client, admin, offset=1).json() == []


def test_odd_emails(client, admin):
    ticket_id = send(client, text="a\x00b", subject="").json()["ticket_id"]
    assert tickets(client, admin, f"/{ticket_id}").json()["messages"][0]["body"] == "ab"
    assert send(client, message_id="2", text="").status_code == 202
    for bad in [
        {"message_id": ""},
        {"message_id": "x" * 256},
        {"from": "not an address"},
        {"text": "x" * 50_001},
        {"text": None},
    ]:
        assert send(client, **bad).status_code == 422, bad
