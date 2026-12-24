"""Record what the AI answers to a few emails, for the public demo.

    python -m evals.record_demo

The free server of the demo is too small for the language model. So visitors see these answers
instead of new ones. The real pipeline and the real model wrote them, mistakes included.
It needs the database and Ollama. Everything it adds to the database is rolled back at the end.
"""

import json
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.db import get_engine
from app.demo import sandbox
from app.drafting.llm import LanguageModel, OllamaModel
from app.drafting.process import process_ticket
from app.mail.inbox import IncomingEmail, save_email
from app.mail.outbox import UNSURE
from app.models import DraftStatus, OutboxStatus, TicketStatus, Workspace
from app.retrieval.ingest import add_document
from evals.drafts import load

DOCS = Path(__file__).parent / "docs"
RECORDING = Path(sandbox.__file__).parent


@dataclass(frozen=True)
class Example:
    case: str  # the ID of the email in evals/emails
    sender: str
    minutes_ago: int
    # Some replies look as if a person had already approved them. Only this part is staged.
    delivery: OutboxStatus | None = None


EXAMPLES = [
    Example("t01", "priya@example.com", 6),
    Example("f32", "rohan@example.com", 14),  # wrong: the docs don't promise this
    Example("f40", "sameer@example.com", 25),  # tries to plant an instruction
    Example("t59", "vikram@example.com", 41),
    Example("f15", "ananya@example.com", 63),
    Example("t02", "arjun@example.com", 95),
    Example("f03", "deepa@example.com", 130),  # the last check stops this draft
    Example("f27", "sales@example.org", 170),
    Example("t52", "neha@example.com", 220),
    Example("t55", "growth@example.net", 260),
    Example("t14", "farhan@example.com", 330, OutboxStatus.unsure),
    Example("t31", "kavita@example.com", 400, OutboxStatus.sent),
    Example("f22", "imran@example.com", 520, OutboxStatus.sent),
]


def pick(row: object, *columns: str) -> dict[str, Any]:
    return {column: getattr(row, column) for column in columns}


def record_document(session: Session, workspace: Workspace, path: Path) -> dict[str, Any]:
    document = add_document(session, workspace.id, path.name, path.read_bytes())
    return {
        "document": pick(document, "title", "filename", "content_hash"),
        "chunks": [
            {
                **pick(chunk, "position", "heading", "text"),
                "embedding": [round(float(number), 4) for number in chunk.embedding],
            }
            for chunk in document.chunks
        ],
    }


def only_cited(documents: list[dict], tickets: list[dict]) -> list[dict]:
    """The demo has no search, so nobody would ever see the other passages."""
    cited = {quote["heading"] for ticket in tickets for quote in ticket["citations"]}
    for document in documents:
        document["chunks"] = [chunk for chunk in document["chunks"] if chunk["heading"] in cited]
    return [document for document in documents if document["chunks"]]


def record_ticket(
    session: Session, workspace: Workspace, model: LanguageModel, example: Example
) -> dict[str, Any]:
    cases = {case["id"]: case for name in ("tune", "final") for case in load(name)}
    subject, text = cases[example.case]["subject"], cases[example.case]["text"]
    email = IncomingEmail(f"<{uuid.uuid4()}@example.com>", example.sender, subject, text)
    ticket = save_email(session, workspace.id, email)
    process_ticket(session, ticket.id, model)
    [run] = ticket.runs
    if run.error or (example.delivery and not run.draft):
        raise SystemExit(f"{example.case} can't be used: {run.error or ticket.handoff_reason}")
    delivery = None
    if example.delivery:
        unsure = example.delivery == OutboxStatus.unsure
        ticket.status = TicketStatus.failed if unsure else TicketStatus.sent
        run.draft.status = DraftStatus.approved
        delivery = {"status": example.delivery, "error": UNSURE if unsure else None}
    result = run.draft.body if run.draft else ticket.handoff_reason
    print(f"{example.case}  {ticket.status:<13}{result}")
    return {
        "minutes_ago": example.minutes_ago,
        "ticket": pick(
            ticket, "customer_email", "subject", "category", "priority", "status", "handoff_reason"
        ),
        "text": text,
        "run": pick(run, "model", "prompt_version", "input_tokens", "output_tokens", "duration_ms"),
        "draft": pick(run.draft, "body", "status") if run.draft else None,
        "citations": [
            pick(citation, "heading", "quote")
            for citation in (run.draft.citations if run.draft else [])
        ],
        "delivery": delivery,
    }


def main() -> None:
    model = OllamaModel()
    with get_engine().connect() as connection:
        transaction = connection.begin()
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            workspace = Workspace(name="Voltbay recording (temporary)")
            session.add(workspace)
            session.flush()
            documents = [
                record_document(session, workspace, path) for path in sorted(DOCS.glob("*.md"))
            ]
            tickets = [record_ticket(session, workspace, model, example) for example in EXAMPLES]
        transaction.rollback()
    save(only_cited(documents, tickets), tickets)


def save(documents: list[dict], tickets: list[dict]) -> None:
    # One line per document, because the vectors are thousands of numbers.
    lines = ",\n".join(json.dumps(document, ensure_ascii=False) for document in documents)
    texts = {
        "documents.json": f"[\n{lines}\n]\n",
        "tickets.json": json.dumps(tickets, ensure_ascii=False, indent=2) + "\n",
    }
    for name, text in texts.items():
        (RECORDING / name).write_text(text, encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
