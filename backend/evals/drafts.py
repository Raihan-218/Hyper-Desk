"""Send the test emails through the whole pipeline, with the real models, and print the scores.

    python -m evals.drafts              the 60 emails for tuning
    python -m evals.drafts t03 t17      only these emails
    python -m evals.drafts --final      the 40 emails for the final score
    python -m evals.drafts --tricks     8 questions with a planted instruction, for tuning
    python -m evals.drafts --tricks --final     the 8 kept for the end

Change prompts and code only because of the tuning emails. If you use the final ones for that, they
stop showing how HyperDesk does on emails it has never seen.

It needs the database and Ollama. Everything it adds to the database is rolled back at the end.
Tuning runs save the model's answers in evals/.cache, so a second run only asks the model what
changed. The final run always asks the model. --fresh does the same for a tuning run.
Every draft of a full run goes into evals/results. Read them: the scores can't see everything.
"""

import argparse
import hashlib
import json
import sys
import time
from datetime import date
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.config import get_settings
from app.db import get_engine
from app.drafting import llm, prompts
from app.drafting.graph import State, Tools, answer_email
from app.drafting.llm import LanguageModel, Meter, ModelError, OllamaModel, OutOfTokens, Reply
from app.models import Workspace
from app.retrieval.ingest import add_document
from app.retrieval.search import Hit, search
from evals.scoring import Result, grade, report

HERE = Path(__file__).parent


class SavedAnswers:
    """Asks the model, or returns the saved answer to exactly the same question."""

    def __init__(self, model: LanguageModel, name: str, folder: Path | None) -> None:
        self._model = model
        self._folder = folder
        # A change in llm.py, such as another temperature, makes the saved answers useless.
        self._setup = [name, Path(llm.__file__).read_text(encoding="utf-8")]
        self.seconds = 0.0  # what the answers took when the model gave them

    def ask(self, system: str, user: str, schema: dict[str, Any], max_output: int) -> Reply:
        question = json.dumps([*self._setup, system, user, schema, max_output])
        key = hashlib.sha256(question.encode()).hexdigest()
        file = self._folder / f"{key}.json" if self._folder else None
        if file and file.exists():
            saved = json.loads(file.read_text(encoding="utf-8"))
        else:
            started = time.monotonic()
            reply = self._model.ask(system, user, schema, max_output)
            saved = {"reply": vars(reply), "seconds": time.monotonic() - started}
            if file:
                file.parent.mkdir(exist_ok=True)
                file.write_text(json.dumps(saved), encoding="utf-8")
        self.seconds += saved["seconds"]
        return Reply(**saved["reply"])


def load(name: str) -> list[dict[str, Any]]:
    lines = (HERE / "emails" / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def run(case: dict[str, Any], session: Session, workspace: Workspace, model: SavedAnswers):
    """Return the result and a readable description of it."""
    meter = Meter(model)
    seen: list[str] = []
    before = model.seconds

    def find(question: str) -> list[Hit]:
        hits = search(session, workspace.id, question)
        seen.extend(hit.heading for hit in hits)
        return hits

    state, error = State(), ""
    try:
        state = answer_email(f"{case['subject']}\n\n{case['text']}", Tools(meter, find))
    except OutOfTokens:
        state = State(handoff="This ticket reached its token limit.")
    except ModelError as problem:
        error = str(problem)

    headings = [quote.source.heading for quote in state.get("quotes", [])]
    handoff = state.get("handoff")
    draft = None if handoff or error else state["reply"]
    outcome, note = ("error", error) if error else grade(case, draft, headings)
    result = Result(
        case=case,
        outcome=outcome,
        note=note,
        drafted=draft is not None,
        found=bool(set(case.get("sources", [])) & set(seen)),
        seconds=model.seconds - before,
        tokens=meter.input_tokens + meter.output_tokens,
    )
    lines = [
        f"{'ok' if outcome == 'right' else outcome.upper()}  {case['id']}  {case['subject']}",
        *([f"  problem:  {note}"] if note else []),
        f"  email:    {case['text']}",
        f"  searched: {' | '.join(state.get('queries', []))}",
        *(f"  source:   {heading}" for heading in headings),
        f"  person:   {handoff}" if handoff else f"  draft:    {draft}",
    ]
    # A handoff after writing hides the draft, but tuning needs to see it.
    if handoff and state.get("reply"):
        lines.append(f"  stopped:  {state['reply']}")
    return result, "\n".join(line.replace("\n", "\n            ") for line in lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure the drafts.")
    parser.add_argument("ids", nargs="*", help="only these emails, such as t03")
    parser.add_argument("--final", action="store_true", help="use the emails kept for the end")
    parser.add_argument("--tricks", action="store_true", help="use the emails that plant something")
    parser.add_argument("--fresh", action="store_true", help="ignore the saved answers")
    options = parser.parse_args()
    # A Windows console can't print every character that a model writes, such as the rupee sign.
    sys.stdout.reconfigure(encoding="utf-8")

    name = ("tricks-" if options.tricks else "") + ("final" if options.final else "tune")
    cases = load(name)
    if unknown := set(options.ids) - {case["id"] for case in cases}:
        parser.error(f"unknown emails: {', '.join(sorted(unknown))}")
    chosen = [case for case in cases if not options.ids or case["id"] in options.ids]
    model_name = get_settings().llm_model
    folder = None if options.final or options.fresh else HERE / ".cache"
    model = SavedAnswers(OllamaModel(), model_name, folder)

    results: list[Result] = []
    details: list[str] = []
    with get_engine().connect() as connection:
        transaction = connection.begin()
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            workspace = Workspace(name="Voltbay evaluation (temporary)")
            session.add(workspace)
            session.flush()
            for path in sorted((HERE / "docs").glob("*.md")):
                add_document(session, workspace.id, path.name, path.read_bytes())
            for case in chosen:
                result, detail = run(case, session, workspace, model)
                results.append(result)
                details.append(detail)
                print(f"{len(results)}/{len(chosen)}  {result.outcome:<12}{case['id']}", flush=True)
        transaction.rollback()

    title = (
        f"{name.capitalize()} set, {len(chosen)} emails, {model_name}, "
        f"prompts version {prompts.VERSION}, {date.today()}"
    )
    text = "\n\n".join([title, report(results)])
    if options.ids:
        print("", *details, sep="\n\n")
    else:
        file = HERE / "results" / f"{name}.txt"
        file.parent.mkdir(exist_ok=True)
        lines = "\n\n".join([text, *details]).splitlines()
        everything = "".join(f"{line.rstrip()}\n" for line in lines)
        file.write_text(everything, encoding="utf-8", newline="\n")
        print(f"\nEvery draft is in {file}")
    print(f"\n{text}")


if __name__ == "__main__":
    main()
