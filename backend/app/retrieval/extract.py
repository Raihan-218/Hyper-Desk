"""Turn an uploaded file into plain text."""

from io import BytesIO
from pathlib import PurePath

from pypdf import PdfReader

MARKDOWN = {".md", ".markdown"}
SUPPORTED = MARKDOWN | {".txt", ".pdf"}
MAX_PAGES = 200


def extract_text(filename: str, data: bytes) -> str:
    """Raise ValueError with a readable message if the file can't be used."""
    suffix = PurePath(filename).suffix.lower()
    if suffix not in SUPPORTED:
        raise ValueError("Upload a .md, .txt or .pdf file.")
    if suffix == ".pdf":
        text = _read_pdf(data)
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError as error:
            raise ValueError("Save the file as UTF-8 text and try again.") from error
    # PostgreSQL can't store NUL characters, and some PDFs contain them.
    text = text.replace("\x00", "").replace("\r\n", "\n").strip()
    if not text:
        raise ValueError("No text found. A scanned PDF needs text recognition first.")
    return text


def _read_pdf(data: bytes) -> str:
    # A damaged PDF can fail in many different ways inside pypdf, hence the broad except.
    try:
        reader = PdfReader(BytesIO(data))
        page_count = len(reader.pages)
        if page_count <= MAX_PAGES:
            return "\n\n".join(page.extract_text() for page in reader.pages)
    except Exception as error:
        raise ValueError("This PDF is damaged or password-protected.") from error
    raise ValueError(f"This PDF has {page_count} pages. The limit is {MAX_PAGES}.")
