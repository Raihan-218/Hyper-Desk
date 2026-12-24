import uuid

import pytest

from app.models import Citation, Draft, DraftStatus, Run, RunStatus, Ticket, TicketStatus
from app.security import create_access_token

BODY = "Hello, you can send it back within 30 days."


@pytest.fixture
def draft(session, admin):
    workspace_id = admin.workspace_id
    ticket = Ticket(
        workspace_id=workspace_id,
        customer_email="priya@example.com",
        subject="Return",
        status=TicketStatus.needs_review,
    )
    run = Run(workspace_id=workspace_id, status=RunStatus.done, model="fake", prompt_version="1")
    run.draft = Draft(
        workspace_id=workspace_id,
        body=BODY,
        citations=[
            Citation(workspace_id=workspace_id, position=0, heading="Returns", quote="30 days.")
        ],
    )
    ticket.runs = [run]
    session.add(ticket)
    session.commit()
    return run.draft


def post(client, user, draft_id, action, **body):
    headers = {"Authorization": f"Bearer {create_access_token(user.id)}"}
    return client.post(f"/drafts/{draft_id}/{action}", json=body, headers=headers)


def test_an_agent_approves_a_draft(client, user, draft):
    response = post(client, user, draft.id, "approve", body=BODY)
    assert response.status_code == 200
    ticket = response.json()
    saved = ticket["runs"][0]["draft"]
    # Approved isn't sent yet. The mail process does that.
    assert (ticket["status"], saved["status"]) == ("approved", "approved")
    assert (saved["edited_body"], saved["reviewer_email"]) == (None, user.email)


def test_an_edit_keeps_the_original(client, user, draft):
    saved = post(client, user, draft.id, "approve", body=" Hi Priya, 30 days. ").json()
    saved = saved["runs"][0]["draft"]
    assert (saved["body"], saved["edited_body"]) == (BODY, "Hi Priya, 30 days.")


def test_a_rejected_draft_goes_to_a_person_with_the_reason(client, user, draft):
    ticket = post(client, user, draft.id, "reject", reason="Wrong product").json()
    assert (ticket["status"], ticket["runs"][0]["draft"]["status"]) == ("needs_human", "rejected")
    assert ticket["handoff_reason"] == "The draft was rejected: Wrong product"


def test_a_draft_is_only_decided_once(client, user, admin, draft):
    assert post(client, user, draft.id, "approve", body=BODY).status_code == 200
    assert post(client, admin, draft.id, "reject", reason="No").status_code == 409
    assert post(client, admin, draft.id, "approve", body="Something else").status_code == 409


def test_another_company_can_not_review_it(client, session, outsider, draft):
    assert post(client, outsider, draft.id, "approve", body=BODY).status_code == 404
    assert post(client, outsider, draft.id, "reject", reason="No").status_code == 404
    session.refresh(draft)
    assert draft.status == DraftStatus.pending


def test_bad_reviews_change_nothing(client, session, user, draft):
    assert client.post(f"/drafts/{draft.id}/approve", json={"body": BODY}).status_code == 401
    assert post(client, user, uuid.uuid4(), "approve", body=BODY).status_code == 404
    assert post(client, user, draft.id, "approve", body="  ").status_code == 422
    assert post(client, user, draft.id, "approve").status_code == 422
    assert post(client, user, draft.id, "reject", reason="").status_code == 422
    session.refresh(draft)
    assert draft.status == DraftStatus.pending
