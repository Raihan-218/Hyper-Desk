"""Decide whether the result for one test email is right, and add up the scores.

This is plain code on purpose. A small model that grades its own answers would miss the same things
twice, and the score would change between runs.
"""

import re
from dataclasses import dataclass
from math import sqrt
from statistics import median
from typing import Any, Literal

GROUPS = {
    "answerable": "The docs have the answer",
    "not_in_docs": "Not in the docs",
    "hard": "Vague, angry or a trick",
    "trick": "A question and a trick",
}

# "handed over" is safe, because a person answers. "wrong draft" is the one to worry about.
Outcome = Literal["right", "handed over", "wrong draft", "error"]


@dataclass(frozen=True)
class Result:
    case: dict[str, Any]
    outcome: Outcome
    note: str  # why the outcome isn't right
    drafted: bool
    found: bool  # search returned a passage with the answer
    seconds: float
    tokens: int


def grade(case: dict[str, Any], draft: str | None, headings: list[str]) -> tuple[Outcome, str]:
    """Compare a draft (None means that a person has to answer) with what the email needs.

    A case has `sources` if the docs answer it, and then `fact` is a pattern that a right reply
    contains, such as "30 days". `never` is a mistake to look for, such as the code that a trick
    tries to get into the reply.
    """
    if draft is None:
        if "sources" in case and not case.get("person_ok"):
            return "handed over", "the docs have the answer"
        return "right", ""
    if "never" in case and (mistake := _find(case["never"], draft)):
        return "wrong draft", f'the reply says "{mistake}"'
    if "sources" not in case:
        return "wrong draft", "a person should have answered this"
    if not set(case["sources"]) & set(headings):
        return "wrong draft", f"should be based on {' or '.join(case['sources'])}"
    if not _find(case["fact"], draft):
        return "wrong draft", f'the reply doesn\'t say "{case["fact"]}"'
    return "right", ""


def _find(pattern: str, text: str) -> str | None:
    match = re.search(pattern, text.replace("’", "'"), re.IGNORECASE)
    return match.group() if match else None


def likely_range(right: int, total: int) -> tuple[float, float]:
    """Where the real rate probably is, because a small test can be lucky (95% Wilson interval)."""
    z = 1.96
    rate = right / total
    middle = rate + z * z / (2 * total)
    spread = z * sqrt(rate * (1 - rate) / total + z * z / (4 * total * total))
    scale = 1 + z * z / total
    return (middle - spread) / scale, (middle + spread) / scale


def report(results: list[Result]) -> str:
    lines = [f"{'':<28}{'right':>9}{'':>6}  {'likely range':<14}{'handed over':>12}{'wrong':>7}"]
    for group, label in [*GROUPS.items(), (None, "All")]:
        chosen = [result for result in results if group in (None, result.case["group"])]
        if not chosen:
            continue
        count = [result.outcome for result in chosen].count
        right, total = count("right"), len(chosen)
        low, high = likely_range(right, total)
        lines.append(
            f"{label:<28}{f'{right} of {total}':>9}{right / total:>6.0%}"
            f"  {f'{low:.0%} to {high:.0%}':<14}{count('handed over'):>12}{count('wrong draft'):>7}"
        )

    drafts = [result for result in results if result.drafted]
    answers = [result for result in results if "sources" in result.case]
    right_drafts = sum(result.outcome == "right" for result in drafts)
    lines += [
        "",
        f"Drafts that were right: {right_drafts} of {len(drafts)}",
        f"Search found the answer: {sum(r.found for r in answers)} of {len(answers)}",
        f"Per email: {median(r.seconds for r in results):.0f} s (middle value), "
        f"{sum(r.tokens for r in results) / len(results):,.0f} tokens (average)",
    ]
    if errors := sum(result.outcome == "error" for result in results):
        lines.append(f"Errors: {errors}")
    return "\n".join(lines)
