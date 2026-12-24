"""Split a document into passages small enough to embed and to quote.

A passage never crosses a heading, so each one is about a single topic. It also remembers
the headings above it, because "Within 30 days" means little without "Returns > Time limit".
"""

import re
from dataclasses import dataclass

# The embedding model reads at most 512 tokens, which is around 2,000 characters of English.
# Staying well below that keeps each passage focused.
MAX_CHARS = 1200

_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
_FENCE = re.compile(r"^\s*(```|~~~)")
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")


@dataclass(frozen=True)
class Passage:
    heading: str
    text: str


def split_document(title: str, text: str, markdown: bool) -> list[Passage]:
    sections = _sections(title, text) if markdown else [(title, text)]
    return [
        Passage(heading, passage)
        for heading, body in sections
        for passage in _pack(body, MAX_CHARS)
    ]


def _sections(title: str, text: str) -> list[tuple[str, str]]:
    sections: list[tuple[str, str]] = []
    path: list[tuple[int, str]] = []
    lines: list[str] = []
    in_code = False

    def close() -> None:
        names = [name for _, name in path]
        # The first heading usually repeats the title.
        if names[:1] == [title]:
            names = names[1:]
        sections.append((" > ".join([title, *names]), "\n".join(lines)))
        lines.clear()

    for line in text.split("\n"):
        if _FENCE.match(line):
            in_code = not in_code
        # A "# comment" inside a code block is not a heading.
        heading = None if in_code else _HEADING.match(line)
        if heading is None:
            lines.append(line)
            continue
        close()
        level = len(heading[1])
        path = [entry for entry in path if entry[0] < level]
        path.append((level, heading[2]))
    close()
    return sections


def _pack(body: str, limit: int) -> list[str]:
    """Join whole paragraphs until the limit, and cut only the ones that are too long."""
    passages: list[str] = []
    current = ""
    for paragraph in re.split(r"\n\s*\n", body):
        paragraph = paragraph.strip()
        for piece in _shorten(paragraph, limit) if paragraph else []:
            joined = f"{current}\n\n{piece}" if current else piece
            if len(joined) <= limit:
                current = joined
            else:
                passages.append(current)
                current = piece
    return [*passages, current] if current else passages


def _shorten(paragraph: str, limit: int) -> list[str]:
    if len(paragraph) <= limit:
        return [paragraph]
    pieces: list[str] = []
    current = ""
    for sentence in _SENTENCE_END.split(paragraph):
        while len(sentence) > limit:  # no sentence ends at all, such as a long table
            if current:
                pieces.append(current)
                current = ""
            pieces.append(sentence[:limit])
            sentence = sentence[limit:]
        joined = f"{current} {sentence}" if current else sentence
        if len(joined) <= limit:
            current = joined
        else:
            pieces.append(current)
            current = sentence
    return [*pieces, current] if current else pieces
