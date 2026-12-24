"""Receiving and sending. Nothing here reaches Gmail: imaplib and smtplib are replaced."""

import re
import smtplib
from datetime import UTC, datetime, timedelta
from email import message_from_bytes, policy

import pytest
from kombu.exceptions import OperationalError
from sqlalchemy import func, select

from app.drafting import recover
from app.mail import gmail as gmail_file
from app.mail.__main__ import our_workspaces, run_once
from app.mail.gmail import Gmail, MaybeSent, NotSent
from app.mail.outbox import WAITS, send_due
from app.models import (
    Direction,
    Draft,
    DraftStatus,
    Message,
    OutboxEmail,
    OutboxStatus,
    Run,
    RunStatus,
    Ticket,
    TicketStatus,
)
from app.security import create_access_token

ME = "shop.owner@gmail.com"
SUPPORT = "shop.owner+support@gmail.com"
BODY = "Hello, you can send it back within 30 days."


def raw_email(number=1, to=SUPPORT, body="How long do I have?", **headers):
    lines = {
        "From": "Priya <Priya@Example.com>",
        "To": to,
        "Subject": "Return",
        "Message-ID": f"<{number}@mail.example.com>",
        "Content-Type": "text/plain; charset=utf-8",
        **{name.replace("_", "-"): value for name, value in headers.items()},
    }
    head = "".join(f"{name}: {value}\r\n" for name, value in lines.items() if value is not None)
    return f"{head}\r\n{body}".encode()


class FakeImap:
    """Answers like Gmail, and fails if the code does more than reading."""

    mailbox: list[bytes] = []
    opened: list[str] = []

    def __init__(self, host, ssl_context, timeout):
        assert ssl_context.check_hostname

    def login(self, user, password):
        assert (user, password) == (ME, "abcdefghijklmnop")

    def select(self, folder, readonly=False):
        assert readonly
        return "OK", [b"1"]

    def uid(self, command, *arguments):
        if command == "SEARCH":
            return "OK", [" ".join(str(n + 1) for n in range(len(self.mailbox))).encode()]
        assert command == "FETCH" and "PEEK" in arguments[1]
        parts = []
        for uid in arguments[0].split(","):
            raw = self.mailbox[int(uid) - 1]
            if "HEADER" in arguments[1]:
                raw = raw.partition(b"\r\n\r\n")[0] + b"\r\n\r\n"
            else:
                self.opened.append(uid)
            parts += [(f"{uid} (UID {uid} BODY[] {{{len(raw)}}}".encode(), raw), b")"]
        return "OK", parts

    def logout(self):
        pass

    shutdown = logout


class FakeSmtp:
    sent: list = []
    problem: Exception | None = None
    login_problem: Exception | None = None

    def __init__(self, host, context, timeout):
        assert context.check_hostname

    def login(self, user, password):
        if self.login_problem:
            raise self.login_problem

    def send_message(self, email):
        if self.problem:
            raise self.problem
        self.sent.append(message_from_bytes(bytes(email), policy=policy.default))

    def quit(self):
        raise smtplib.SMTPServerDisconnected("Gmail hung up early")


@pytest.fixture(autouse=True)
def servers(monkeypatch):
    monkeypatch.setattr(FakeImap, "mailbox", [])
    monkeypatch.setattr(FakeImap, "opened", [])
    monkeypatch.setattr(FakeSmtp, "sent", [])
    monkeypatch.setattr(gmail_file.imaplib, "IMAP4_SSL", FakeImap)
    monkeypatch.setattr(gmail_file.smtplib, "SMTP_SSL", FakeSmtp)


@pytest.fixture(autouse=True)
def queue(monkeypatch):
    queued = []
    monkeypatch.setattr(recover, "enqueue_ticket", queued.append)
    return queued


@pytest.fixture
def gmail():
    return Gmail(ME, "abcd efgh ijkl mnop")


@pytest.fixture
def workspace(session, admin):
    admin.workspace.support_email = SUPPORT
    session.commit()
    return admin.workspace


def count(session, table):
    return session.scalar(select(func.count()).select_from(table))


# --- receiving ---


def test_a_new_email_becomes_one_queued_ticket(session, gmail, workspace, queue):
    FakeImap.mailbox = [raw_email()]
    run_once(session, gmail)
    run_once(session, gmail)  # finds the same email again
    ticket = session.scalars(select(Ticket)).one()
    assert (ticket.customer_email, ticket.subject) == ("priya@example.com", "Return")
    assert ticket.messages[0].body == "How long do I have?"
    assert queue == [ticket.id]
    assert FakeImap.opened == ["1"]  # the second round only looked at the headers


def test_private_emails_are_never_opened(session, gmail, workspace):
    FakeImap.mailbox = [
        raw_email(1, to=ME),
        raw_email(2, to="shop.owner+bank@gmail.com"),
        raw_email(3, to=f"Friend <friend@example.com>, {SUPPORT.upper()}"),
    ]
    run_once(session, gmail)
    assert FakeImap.opened == ["3"]
    assert count(session, Ticket) == 1


def test_a_plain_gmail_address_is_refused_unless_it_was_allowed(session, gmail, workspace):
    workspace.support_email = ME
    session.commit()
    FakeImap.mailbox = [raw_email(to=ME)]
    assert our_workspaces(session, gmail) == []
    with pytest.raises(ValueError):
        gmail.new_emails(ME, lambda ids: set())
    assert FakeImap.opened == []
    allowed = Gmail(ME, "abcdefghijklmnop", only_for_support=True)
    assert our_workspaces(session, allowed) == [workspace]


def test_companies_with_another_mailbox_are_left_alone(session, gmail, workspace, outsider):
    outsider.workspace.support_email = "help@other.example.com"
    session.commit()
    assert our_workspaces(session, gmail) == [workspace]
    assert gmail.owns("shopowner+x@googlemail.com")


def test_automatic_replies_are_skipped(session, gmail, workspace):
    FakeImap.mailbox = [raw_email(1, Auto_Submitted="auto-replied"), raw_email(2)]
    run_once(session, gmail)
    assert FakeImap.opened == ["2"]


def test_odd_emails_do_not_block_the_others(session, gmail, workspace):
    html = "<head><title>x</title></head><p>Hi &amp; hello</p><style>p{}</style><p>Bye</p>"
    FakeImap.mailbox = [
        raw_email(1, From="nobody"),
        raw_email(2, Content_Type="text/plain; charset=made-up", body="Odd"),
        raw_email(3, Content_Type="text/html", body=html),
        raw_email(4, Message_ID=None, body="No ID"),
        raw_email(5, Message_ID=f"<{'x' * 300}@example.com>", body="Long ID"),
        raw_email(6, Subject="a\x00b", body="NUL \x00"),
    ]
    run_once(session, gmail)
    run_once(session, gmail)
    bodies = sorted(session.scalars(select(Message.body)))
    assert bodies == ["Hi & hello\nBye", "Long ID", "NUL", "No ID", "Odd"]
    assert FakeImap.opened == ["1", "2", "3", "4", "5", "6"]


# --- approving and sending ---


@pytest.fixture
def approved(client, session, workspace, user):
    """The outbox row of a reply that a person just approved."""
    ticket = Ticket(
        workspace_id=workspace.id,
        customer_email="priya@example.com",
        subject="Return\r\nBcc: everyone@example.com",
        status=TicketStatus.needs_review,
        messages=[
            Message(
                workspace_id=workspace.id,
                direction=Direction.inbound,
                body="How long?",
                provider_message_id="<1@mail.example.com>",
            )
        ],
    )
    run = Run(workspace_id=workspace.id, status=RunStatus.done, model="fake", prompt_version="1")
    run.draft = Draft(workspace_id=workspace.id, body="The AI's text")
    ticket.runs = [run]
    session.add(ticket)
    session.commit()
    assert post(client, user, f"/drafts/{run.draft.id}/approve", body=BODY).status_code == 200
    return session.scalars(select(OutboxEmail)).one()


def post(client, user, path, **body):
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    return client.post(path, json=body, headers=headers)


def due_now(session, row):
    row.next_attempt_at = datetime.now(UTC) - timedelta(seconds=1)
    session.commit()


def test_an_approved_reply_is_sent_once(session, gmail, approved):
    run_once(session, gmail)
    run_once(session, gmail)
    [email] = FakeSmtp.sent
    assert email.get_content().strip() == BODY  # what the person approved, not the AI's text
    assert (email["To"], email["Reply-To"]) == ("priya@example.com", SUPPORT)
    assert email["From"] == f"Acme <{ME}>"
    assert email["Subject"] == "Re: Return Bcc: everyone@example.com"
    assert email["Bcc"] is None
    assert email["In-Reply-To"] == "<1@mail.example.com>"
    assert (approved.status, approved.attempts) == (OutboxStatus.sent, 1)
    assert approved.ticket.status == TicketStatus.sent
    assert [(m.direction, m.body) for m in approved.ticket.messages][-1] == ("outbound", BODY)


def test_nothing_is_sent_without_an_approval(session, gmail, approved):
    approved.draft.status = DraftStatus.pending
    session.commit()
    run_once(session, gmail)
    assert FakeSmtp.sent == []


@pytest.mark.parametrize(
    "problem",
    [
        smtplib.SMTPDataError(451, b"Try later"),
        smtplib.SMTPRecipientsRefused({"priya@example.com": (450, b"Try later")}),
        smtplib.SMTPDataError(550, b"5.4.5 Daily user sending limit exceeded"),
    ],
)
def test_a_temporary_problem_is_tried_again_later(session, gmail, approved, monkeypatch, problem):
    with monkeypatch.context() as patch:
        patch.setattr(FakeSmtp, "problem", problem)
        run_once(session, gmail)
    assert (approved.status, approved.attempts) == (OutboxStatus.pending, 1)
    assert approved.next_attempt_at > datetime.now(UTC)
    run_once(session, gmail)  # not due yet
    assert FakeSmtp.sent == []
    due_now(session, approved)
    run_once(session, gmail)
    assert len(FakeSmtp.sent) == 1
    assert approved.error is None


def test_attempts_are_limited(session, client, user, gmail, approved, monkeypatch):
    with monkeypatch.context() as patch:
        patch.setattr(FakeSmtp, "login_problem", smtplib.SMTPAuthenticationError(535, b"No"))
        for _ in range(len(WAITS) + 3):
            due_now(session, approved)
            run_once(session, gmail)
    assert (approved.status, approved.attempts) == (OutboxStatus.failed, len(WAITS) + 1)
    assert approved.ticket.status == TicketStatus.failed
    # A person can start again.
    path = f"/tickets/{approved.ticket_id}/retry"
    assert post(client, user, path).json()["status"] == "approved"
    assert post(client, user, path).status_code == 409
    run_once(session, gmail)
    assert len(FakeSmtp.sent) == 1


def test_an_address_that_does_not_exist_is_not_tried_again(
    session, gmail, approved, monkeypatch, caplog
):
    answer = b"No such user: priya@example.com"
    refused = smtplib.SMTPRecipientsRefused({"priya@example.com": (550, answer)})
    monkeypatch.setattr(FakeSmtp, "problem", refused)
    run_once(session, gmail)
    assert (approved.status, approved.attempts) == (OutboxStatus.failed, 1)
    assert "No such user" in approved.error
    assert "not sent" in caplog.text
    assert "priya" not in caplog.text


@pytest.mark.parametrize(
    "problem", [TimeoutError(), smtplib.SMTPServerDisconnected(), RuntimeError("a bug")]
)
def test_a_doubtful_email_is_never_sent_again_by_itself(
    session, client, user, gmail, approved, monkeypatch, problem
):
    with monkeypatch.context() as patch:
        patch.setattr(FakeSmtp, "problem", problem)
        run_once(session, gmail)
    due_now(session, approved)
    run_once(session, gmail)
    assert FakeSmtp.sent == []
    assert approved.status == OutboxStatus.unsure
    assert approved.ticket.status == TicketStatus.failed

    path = f"/tickets/{approved.ticket_id}/mark-sent"
    assert post(client, user, path).json()["delivery"]["status"] == "sent"
    assert post(client, user, path).status_code == 409


def test_a_crash_while_sending_leaves_a_doubtful_email(session, gmail, approved, monkeypatch):
    def crash(email):
        raise KeyboardInterrupt

    with monkeypatch.context() as patch:
        patch.setattr(gmail, "send", crash)
        with pytest.raises(KeyboardInterrupt):
            run_once(session, gmail)
    assert approved.status == OutboxStatus.sending
    run_once(session, gmail)  # another process could still be sending it
    assert approved.status == OutboxStatus.sending
    due_now(session, approved)
    run_once(session, gmail)
    assert approved.status == OutboxStatus.unsure
    assert FakeSmtp.sent == []


def test_other_companies_can_not_send_or_retry(session, client, gmail, approved, outsider):
    for action in ("retry", "mark-sent"):
        path = f"/tickets/{approved.ticket_id}/{action}"
        assert post(client, outsider, path).status_code == 404
        assert client.post(path).status_code == 401
    send_due(session, gmail, [outsider.workspace])
    assert FakeSmtp.sent == []


def test_gmail_errors_say_whether_the_email_may_have_gone_out(gmail, monkeypatch):
    monkeypatch.setattr(FakeSmtp, "problem", ConnectionResetError())
    with pytest.raises(MaybeSent):
        gmail.send(None)
    monkeypatch.setattr(FakeSmtp, "login_problem", ConnectionResetError())
    with pytest.raises(NotSent) as error:
        gmail.send(None)
    assert error.value.can_retry
    assert not re.search("abcd", str(error.value))


# --- stuck tickets ---


@pytest.fixture
def ticket(session, workspace):
    ticket = Ticket(workspace_id=workspace.id, customer_email="a@example.com", subject="Hi")
    session.add(ticket)
    session.commit()
    return ticket


def add_run(session, ticket, status, minutes_ago):
    created_at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
    run = Run(
        workspace_id=ticket.workspace_id,
        ticket_id=ticket.id,
        status=status,
        model="fake",
        prompt_version="1",
        created_at=created_at,
    )
    session.add(run)
    session.commit()
    return run


def test_a_ticket_waits_for_a_broken_queue(session, ticket, queue, monkeypatch):
    def broken(ticket_id):
        raise OperationalError("Redis is down")

    with monkeypatch.context() as patch:
        patch.setattr(recover, "enqueue_ticket", broken)
        run_once(session, None)
    run_once(session, None)
    run_once(session, None)
    assert queue == [ticket.id]


def test_a_stopped_worker_does_not_lose_the_ticket(session, ticket, queue):
    ticket.status = TicketStatus.processing
    run = add_run(session, ticket, RunStatus.running, minutes_ago=5)
    run_once(session, None)
    assert ticket.status == TicketStatus.processing  # it may still be working
    run.created_at -= recover.MAX_RUN
    session.commit()
    run_once(session, None)
    assert run.status == RunStatus.failed
    assert queue == [ticket.id]


def test_a_failed_draft_is_tried_three_times(session, client, user, ticket, queue):
    for runs in (1, 2, 3):
        add_run(session, ticket, RunStatus.failed, minutes_ago=2)
        ticket.status = TicketStatus.failed
        session.commit()
        run_once(session, None)
        assert len(queue) == min(runs, 2)
    assert ticket.status == TicketStatus.failed
    assert post(client, user, f"/tickets/{ticket.id}/retry").json()["status"] == "new"
    run_once(session, None)
    assert len(queue) == 3
