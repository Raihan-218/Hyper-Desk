from app.retrieval.chunking import MAX_CHARS, split_document


def headings(text):
    return [p.heading for p in split_document("Returns", text, markdown=True)]


def test_each_passage_keeps_the_headings_above_it():
    text = "# Returns\nIntro.\n## Time limit\n30 days.\n### Sale items\n14 days.\n## Cost\nFree."
    assert headings(text) == [
        "Returns",
        "Returns > Time limit",
        "Returns > Time limit > Sale items",
        "Returns > Cost",
    ]


def test_headings_without_text_are_skipped():
    assert headings("# Returns\n## Empty\n## Cost\nFree.") == ["Returns > Cost"]


def test_a_comment_in_a_code_block_is_not_a_heading():
    [passage] = split_document("Setup", "```\n# install\npip install x\n```", markdown=True)
    assert "# install" in passage.text


def test_plain_text_has_no_headings():
    [passage] = split_document("Notes", "# not a heading\nbody", markdown=False)
    assert (passage.heading, passage.text) == ("Notes", "# not a heading\nbody")


def test_long_text_is_split_without_losing_anything():
    sentences = [f"Sentence number {i} explains one more detail." for i in range(200)]
    text = " ".join(sentences[:100]) + "\n\n" + " ".join(sentences[100:]) + "\n\n" + "x" * 3000
    passages = split_document("Long", text, markdown=False)
    assert all(0 < len(p.text) <= MAX_CHARS for p in passages)
    joined = "".join(p.text for p in passages)
    assert "".join(joined.split()) == "".join(text.split())
    assert all(any(s in p.text for p in passages) for s in sentences)


def test_short_paragraphs_share_a_passage():
    [passage] = split_document("Short", "One.\n\nTwo.\n\nThree.", markdown=False)
    assert passage.text == "One.\n\nTwo.\n\nThree."
