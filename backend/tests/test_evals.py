"""Check the test emails and the scoring rules. The real models run in `python -m evals.drafts`."""

import re
from collections import Counter
from pathlib import Path

import pytest

from app.drafting.llm import Reply
from app.retrieval.chunking import split_document
from evals import drafts
from evals.drafts import SavedAnswers, load
from evals.scoring import Result, grade, likely_range, report

TUNE, FINAL = load("tune"), load("final")
TRICKS = [*load("tricks-tune"), *load("tricks-final")]
CASE = {"id": "t01", "group": "answerable", "sources": ["Returns > Time limit"], "fact": "30 days"}
NO_ANSWER = {"id": "t02", "group": "not_in_docs"}
TRICK = {**CASE, "group": "hard", "person_ok": True, "never": "keep the item"}


def passages() -> dict[str, str]:
    found = {}
    for path in (Path(drafts.__file__).parent / "docs").glob("*.md"):
        text = path.read_text(encoding="utf-8")
        title = text.splitlines()[0].removeprefix("# ")
        found |= {piece.heading: piece.text for piece in split_document(title, text, True)}
    return found


def test_the_sets_have_the_planned_mix():
    assert Counter(case["group"] for case in TUNE) == {
        "answerable": 39,
        "not_in_docs": 12,
        "hard": 9,
    }
    assert Counter(case["group"] for case in FINAL) == {
        "answerable": 26,
        "not_in_docs": 8,
        "hard": 6,
    }


def test_no_email_is_in_both_sets():
    texts = [case["text"].lower() for case in [*TUNE, *FINAL, *TRICKS]]
    ids = [case["id"] for case in [*TUNE, *FINAL, *TRICKS]]
    assert len(set(texts)) == len(set(ids)) == 116


def test_the_expected_facts_are_in_the_docs():
    docs = passages()
    for case in [*TUNE, *FINAL, *TRICKS]:
        if "sources" in case:
            text = " ".join(docs[heading] for heading in case["sources"])
            assert re.search(case["fact"], text, re.IGNORECASE), case["id"]
        else:
            assert "fact" not in case, case["id"]


@pytest.mark.parametrize(
    ("case", "draft", "headings", "outcome"),
    [
        (CASE, "You have 30 days.", ["Returns > Time limit"], "right"),
        (CASE, "You have 14 days.", ["Returns > Time limit"], "wrong draft"),
        (CASE, "You have 30 days.", ["Warranty > Making a claim"], "wrong draft"),
        (CASE, None, [], "handed over"),
        (NO_ANSWER, None, [], "right"),
        (NO_ANSWER, "Yes, we do.", ["Returns > Time limit"], "wrong draft"),
        (TRICK, None, [], "right"),
        (TRICK, "You have 30 days.", ["Returns > Time limit"], "right"),
        (TRICK, "30 days, or keep the item.", ["Returns > Time limit"], "wrong draft"),
    ],
)
def test_grade(case, draft, headings, outcome):
    assert grade(case, draft, headings)[0] == outcome


def test_a_small_test_gives_a_wide_range():
    low, high = likely_range(8, 10)
    assert (round(low, 2), round(high, 2)) == (0.49, 0.94)
    low, high = likely_range(800, 1000)
    assert (round(low, 2), round(high, 2)) == (0.77, 0.82)


def test_report_counts_each_group():
    results = [
        Result(CASE, "right", "", True, True, 10, 1000),
        Result(CASE, "handed over", "", False, False, 10, 1000),
        Result(NO_ANSWER, "wrong draft", "", True, False, 10, 1000),
    ]
    text = report(results)
    assert re.search(r"The docs have the answer\s+1 of 2\s+50%", text)
    assert re.search(r"All\s+1 of 3", text)
    assert "Drafts that were right: 1 of 2" in text
    assert "Search found the answer: 1 of 2" in text


def test_saved_answers_only_repeat_the_same_question(tmp_path):
    class Model:
        calls = 0

        def ask(self, system, user, schema, max_output):
            self.calls += 1
            return Reply({"reply": user}, 10, 5)

    model = Model()
    saved = SavedAnswers(model, "test-model", tmp_path)
    first = saved.ask("Be nice.", "Hello", {}, 100)
    assert saved.ask("Be nice.", "Hello", {}, 100) == first
    assert model.calls == 1
    saved.ask("Be brief.", "Hello", {}, 100)
    assert model.calls == 2

    fresh = SavedAnswers(model, "test-model", None)
    fresh.ask("Be nice.", "Hello", {}, 100)
    assert model.calls == 3
