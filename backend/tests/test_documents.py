from io import BytesIO

import pytest
from pypdf import PdfWriter
from sqlalchemy import func, select

from app.api import documents
from app.models import Chunk
from app.retrieval import embedding
from app.retrieval.search import find_codes
from app.security import create_access_token
from tests.conftest import fake_embedding

GUIDE = b"""# Returns
## Time limit
Send items back within 30 days of delivery.
## Refunds
Money goes back to the original card within five days.
"""
ERRORS = b"# Error codes\n## VB-4021\nThe battery is too hot. Let it cool down.\n"


def auth(user):
    return {"Authorization": f"Bearer {create_access_token(user.id)}"}


def upload(client, user, data=GUIDE, name="returns.md"):
    return client.post("/documents", files={"file": (name, data)}, headers=auth(user))


def find(client, user, q, **params):
    return client.get("/search", params={"q": q, **params}, headers=auth(user))


def make_pdf(text):
    """A one-page PDF, written by hand because pypdf can't draw text."""
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R"
        b"/Resources<</Font<</F1 5 0 R>>>>>>",
        b"<</Length %d>>stream\n%s\nendstream" % (len(stream), stream),
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
    ]
    out, offsets = b"%PDF-1.4\n", []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj%s\nendobj\n" % (number, body)
    table = b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    start = len(out)
    out += b"xref\n0 6\n0000000000 65535 f \n" + table
    return out + b"trailer<</Size 6/Root 1 0 R>>\nstartxref\n%d\n%%%%EOF" % start


def test_upload_list_search_delete(client, session, admin):
    created = upload(client, admin)
    assert created.status_code == 201
    assert (created.json()["title"], created.json()["passages"]) == ("Returns", 2)
    assert client.get("/documents", headers=auth(admin)).json() == [created.json()]

    top = find(client, admin, "how many days to send items back").json()[0]
    assert top["heading"] == "Returns > Time limit"
    assert top["text"] == "Send items back within 30 days of delivery."

    url = f"/documents/{created.json()['id']}"
    assert client.delete(url, headers=auth(admin)).status_code == 204
    assert client.get("/documents", headers=auth(admin)).json() == []
    assert session.scalar(select(func.count(Chunk.id))) == 0


@pytest.mark.parametrize("mode", ["hybrid", "vector"])
def test_every_search_mode_finds_an_error_code(client, admin, mode):
    upload(client, admin)
    upload(client, admin, ERRORS, "errors.md")
    hits = find(client, admin, "what does VB-4021 mean?", mode=mode).json()
    assert hits[0]["heading"] == "Error codes > VB-4021"
    assert len({h["chunk_id"] for h in hits}) == len(hits)


def test_an_exact_code_beats_a_closer_meaning(client, admin, monkeypatch):
    upload(client, admin)
    upload(client, admin, ERRORS, "errors.md")
    # A model that is wrong: it puts the refund passage closest.
    monkeypatch.setattr(embedding, "embed_query", lambda q: fake_embedding("refunds card money"))
    assert find(client, admin, "vb-4021?", mode="vector").json()[0]["title"] == "Returns"
    assert find(client, admin, "vb-4021?").json()[0]["heading"] == "Error codes > VB-4021"


def test_only_words_with_letters_and_digits_count_as_codes():
    question = "On 2 May 2025 my VB-4021 (IP67, model x9_b) cost 5,000 rupees, e-mail me"
    assert find_codes(question) == ["VB-4021", "IP67", "x9_b"]


def test_a_company_never_sees_another_companys_documents(client, admin, outsider):
    document = upload(client, admin).json()
    assert client.get("/documents", headers=auth(outsider)).json() == []
    for mode in ["hybrid", "vector"]:
        assert find(client, outsider, "send items back", mode=mode).json() == []
    url = f"/documents/{document['id']}"
    assert client.delete(url, headers=auth(outsider)).status_code == 404
    assert len(client.get("/documents", headers=auth(admin)).json()) == 1


def test_agents_can_read_but_not_change(client, user, admin):
    document = upload(client, admin).json()
    assert upload(client, user, ERRORS).status_code == 403
    assert client.delete(f"/documents/{document['id']}", headers=auth(user)).status_code == 403
    assert find(client, user, "refunds").status_code == 200
    assert client.get("/documents", headers=auth(user)).status_code == 200


def test_everything_needs_a_login(client):
    assert client.get("/documents").status_code == 401
    assert client.post("/documents", files={"file": ("a.md", b"x")}).status_code == 401
    assert client.get("/search", params={"q": "x"}).status_code == 401


def test_the_same_file_is_only_added_once_per_company(client, admin, outsider):
    assert upload(client, admin).status_code == 201
    assert upload(client, admin, name="copy.md").status_code == 409
    assert upload(client, outsider).status_code == 201


def test_two_uploads_at_the_same_moment(client, session, admin, monkeypatch):
    """Both pass the first check, so the database has to refuse the second one."""
    upload(client, admin)
    monkeypatch.setattr(session, "scalar", lambda *args: None)
    assert upload(client, admin).status_code == 409


def test_pdf_and_text_files(client, admin):
    assert (
        upload(client, admin, make_pdf("Chargers have a two year warranty"), "a.pdf").json()[
            "passages"
        ]
        == 1
    )
    assert "two year" in find(client, admin, "charger warranty").json()[0]["text"]
    assert (
        upload(client, admin, "\ufeffCafé hours".encode(), "Hours.txt").json()["title"] == "Hours"
    )


def test_unusable_files_are_explained(client, admin):
    blank = BytesIO()
    writer = PdfWriter()
    writer.add_blank_page(100, 100)
    writer.write(blank)
    locked = BytesIO()
    writer.encrypt("secret")
    writer.write(locked)
    bad = {
        "photo.png": b"x",
        "noextension": b"x",
        "empty.md": b"  \n",
        "headings.md": b"# Only\n## Headings",
        "latin.txt": "café".encode("latin-1"),
        "broken.pdf": b"%PDF-1.4 nonsense",
        "blank.pdf": blank.getvalue(),
        "locked.pdf": locked.getvalue(),
        "long.txt": b"word " * 50_000,
    }
    for name, data in bad.items():
        response = upload(client, admin, data, name)
        assert response.status_code == 422, name
        assert isinstance(response.json()["detail"], str), name


def test_file_size_limit(client, admin, monkeypatch):
    monkeypatch.setattr(documents, "MAX_BYTES", 10)
    assert upload(client, admin).status_code == 413


@pytest.mark.parametrize(
    "q", ["the of and", "!!! &|() ' \\ :*", "https://x.test/?a=1&b=2", "é" * 500]
)
def test_odd_questions_do_not_break_search(client, admin, q):
    upload(client, admin)
    assert find(client, admin, q).status_code == 200


def test_search_limits(client, admin):
    upload(client, admin)
    assert len(find(client, admin, "days", limit=1).json()) == 1
    assert find(client, admin, "").status_code == 422
    assert find(client, admin, "x" * 501).status_code == 422
