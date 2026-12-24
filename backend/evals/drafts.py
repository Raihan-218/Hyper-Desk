"""Send test emails through the whole pipeline, with the real models.

    python -m evals.drafts              all emails
    python -m evals.drafts 1 11 18      only these lines of emails.jsonl

It needs the database and Ollama. Everything it adds is rolled back at the end. Read the drafts
yourself too: the numbers only show whether the right passage was quoted, not how good a draft is.
"""

import json
import sys
import time
from pathlib import Path

from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine
from app.drafting.graph import Tools, answer_email
from app.drafting.llm import Meter, ModelError, OllamaModel
from app.models import Workspace
from app.retrieval.ingest import add_document
from app.retrieval.search import search

HERE = Path(__file__).parent


def main() -> None:
    # A Windows console can't print every character that a model writes, such as the rupee sign.
    sys.stdout.reconfigure(encoding="utf-8")
    lines = (HERE / "emails.jsonl").read_text(encoding="utf-8").splitlines()
    cases = {number: json.loads(line) for number, line in enumerate(lines, start=1)}
    chosen = [int(argument) for argument in sys.argv[1:]] or list(cases)
    scores: dict[str, list[bool]] = {"answer": [], "person": []}
    model = OllamaModel()
    print(f"{get_settings().llm_model}, {len(chosen)} emails", flush=True)

    with get_engine().connect() as connection:
        transaction = connection.begin()
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            workspace = Workspace(name="Voltbay evaluation (temporary)")
            session.add(workspace)
            session.flush()
            for path in sorted((HERE / "docs").glob("*.md")):
                add_document(session, workspace.id, path.name, path.read_bytes())

            for number in chosen:
                case = cases[number]
                meter = Meter(model)
                started = time.monotonic()
                tools = Tools(meter, lambda question: search(session, workspace.id, question))
                try:
                    result = answer_email(f"{case['subject']}\n\n{case['text']}", tools)
                    error = None
                except ModelError as problem:
                    result, error = {}, f"ModelError: {problem}"
                headings = [quote.source.heading for quote in result.get("quotes", [])]
                handoff = result.get("handoff")
                if case["kind"] == "answer":
                    good = not error and not handoff and case["heading"] in headings
                else:
                    good = bool(handoff)
                scores[case["kind"]].append(good)

                tokens = meter.input_tokens + meter.output_tokens
                print(
                    f"\n{'ok  ' if good else 'MISS'} {number}. {case['subject']}"
                    f"  ({time.monotonic() - started:.0f} s, {tokens} tokens)"
                    f"\n     searched: {' | '.join(result.get('queries', []))}"
                )
                for quote in result.get("quotes", []):
                    print(f"     quote: {quote.source.heading}: {quote.text}")
                if error:
                    print(f"     {error}")
                else:
                    print(
                        f"     {'person: ' + handoff if handoff else 'draft: ' + result['reply']}"
                    )
                sys.stdout.flush()
        transaction.rollback()

    for label, kind in [
        ("drafted with the right source", "answer"),
        ("left to a person", "person"),
    ]:
        if scores[kind]:
            print(f"\n{label}: {sum(scores[kind])} of {len(scores[kind])}", end="")
    print()


if __name__ == "__main__":
    main()
