"""Measure how often search finds the right passage, with the real embedding model.

    python -m evals.retrieval

It needs the database, but everything it adds is rolled back at the end. It fails if search got
much worse, so the checks on GitHub notice it.
The help docs and questions belong to Voltbay, an invented shop.
"""

import json
from pathlib import Path
from typing import get_args

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.models import Chunk, Workspace
from app.retrieval.ingest import add_document
from app.retrieval.search import Mode, search

HERE = Path(__file__).parent
TOP = 5
NEEDED = 0.9  # of the answers in the top 5


def main() -> None:
    lines = (HERE / "retrieval.jsonl").read_text(encoding="utf-8").splitlines()
    cases = [json.loads(line) for line in lines]

    with get_engine().connect() as connection:
        transaction = connection.begin()
        with Session(connection, join_transaction_mode="create_savepoint") as session:
            workspace = Workspace(name="Voltbay evaluation (temporary)")
            session.add(workspace)
            session.flush()
            for path in sorted((HERE / "docs").glob("*.md")):
                add_document(session, workspace.id, path.name, path.read_bytes())

            in_workspace = Chunk.workspace_id == workspace.id
            headings = set(session.scalars(select(Chunk.heading).where(in_workspace)))
            unknown = {case["heading"] for case in cases} - headings
            if unknown:
                raise SystemExit(f"No passage has these headings: {unknown}")

            print(f"{len(cases)} questions, {len(headings)} passages\n")
            print(f"{'mode':<10}{'first':>8}{'top ' + str(TOP):>8}")
            missed: dict[str, list[str]] = {}
            share: dict[str, float] = {}
            for mode in get_args(Mode):
                first = found = 0
                missed[mode] = []
                for case in cases:
                    hits = search(session, workspace.id, case["question"], TOP, mode)
                    results = [hit.heading for hit in hits]
                    first += results[:1] == [case["heading"]]
                    if case["heading"] in results:
                        found += 1
                    else:
                        missed[mode].append(case["question"])
                share[mode] = found / len(cases)
                print(f"{mode:<10}{first / len(cases):>8.0%}{share[mode]:>8.0%}")
        transaction.rollback()

    for mode, questions in missed.items():
        print(f"\nNot in the top {TOP} with {mode}:")
        for question in questions:
            print(f"  {question}")
    # The app uses hybrid. The other one is only for comparison.
    if share["hybrid"] < NEEDED:
        raise SystemExit(f"\nSearch got worse. It needs {NEEDED:.0%} in the top {TOP}.")


if __name__ == "__main__":
    main()
