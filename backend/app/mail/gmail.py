"""The only file that talks to Gmail. To use another email provider, replace this class.

This may be somebody's personal mailbox. So it is opened read-only, which can't delete, move or mark
anything, and only emails to the support address are read.
"""

import hashlib
import imaplib
import logging
import re
import smtplib
import ssl
from collections.abc import Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import getaddresses
from html.parser import HTMLParser

from email_validator import EmailNotValidError, validate_email

from app.config import get_settings
from app.mail.inbox import MAX_SUBJECT, MAX_TEXT, IncomingEmail
from app.security import normalize_email

logger = logging.getLogger(__name__)

IMAP_HOST = "imap.gmail.com"
SMTP_HOST = "smtp.gmail.com"
TIMEOUT_SECONDS = 30
# How far back to look. HyperDesk can be off for this long without missing an email.
DAYS = 7
# A flood of emails is spread over several rounds.
MAX_PER_ROUND = 20
# Enough for the text. Large attachments come after it and are not downloaded.
MAX_BYTES = 1_000_000
HEADERS = "BODY.PEEK[HEADER.FIELDS (MESSAGE-ID FROM TO CC DATE AUTO-SUBMITTED)]"


class NotSent(Exception):
    """Gmail did not take the email, for sure."""

    def __init__(self, reason: str, can_retry: bool) -> None:
        super().__init__(reason)
        self.can_retry = can_retry


class MaybeSent(Exception):
    """The connection broke at a moment when Gmail may already have taken the email."""


class Gmail:
    def __init__(self, address: str, app_password: str, only_for_support: bool = False) -> None:
        self.address = normalize_email(address)
        # Google shows the password in groups of four letters.
        self._password = "".join(app_password.split())
        self._only_for_support = only_for_support
        self._tls = ssl.create_default_context()
        self._unreadable: set[str] = set()  # so that each one is only opened once

    @classmethod
    def from_settings(cls) -> "Gmail | None":
        settings = get_settings()
        if not (settings.gmail_address and settings.gmail_app_password):
            return None
        return cls(
            settings.gmail_address,
            settings.gmail_app_password.get_secret_value(),
            settings.gmail_only_for_support,
        )

    def owns(self, support_email: str) -> bool:
        """you+support@gmail.com arrives in the mailbox of you@gmail.com."""
        return _without_plus(support_email) == _without_plus(self.address)

    def may_read(self, support_email: str) -> bool:
        """The plain address gets private emails too, so it is only read if that was allowed."""
        return "+" in support_email.split("@")[0] or self._only_for_support

    # --- receiving ---

    def connect(self) -> imaplib.IMAP4_SSL:
        imap = imaplib.IMAP4_SSL(IMAP_HOST, ssl_context=self._tls, timeout=TIMEOUT_SECONDS)
        try:
            imap.login(self.address, self._password)
            _ok(imap.select("INBOX", readonly=True))
        except BaseException:
            imap.shutdown()
            raise
        return imap

    def new_emails(
        self, support_email: str, known: Callable[[list[str]], set[str]]
    ) -> list[IncomingEmail]:
        """Recent emails to this address, without those whose message IDs are known already.

        There is no "last seen" position that could get lost. Every round looks at the last days
        again, and the message IDs in the database say what is new.
        """
        if not (self.owns(support_email) and self.may_read(support_email)):
            raise ValueError(f"{support_email} may not be read")
        imap = self.connect()
        try:
            candidates = self._headers(imap, support_email)
            old = known([message_id for message_id, _ in candidates])
            found = []
            for message_id, uid in candidates:
                if message_id in old | self._unreadable or len(found) == MAX_PER_ROUND:
                    continue
                raw = _fetch(imap, uid, f"BODY.PEEK[]<0.{MAX_BYTES}>")
                try:
                    found.append(_read(message_id, raw[uid]))
                except (EmailNotValidError, LookupError, ValueError) as error:
                    # One broken email must not block the ones after it.
                    logger.warning("Email %s is skipped, it can't be read: %s", message_id, error)
                    self._unreadable.add(message_id)
            return found
        finally:
            with suppress(OSError, imaplib.IMAP4.error):
                imap.logout()

    def _headers(self, imap: imaplib.IMAP4_SSL, support_email: str) -> list[tuple[str, str]]:
        since = (datetime.now(UTC) - timedelta(days=DAYS)).strftime("%d-%b-%Y")
        address = f'"{support_email}"'
        data = _ok(imap.uid("SEARCH", "SINCE", since, "OR", "TO", address, "CC", address))
        uids = (data[0] or b"").decode().split()
        if not uids:
            return []
        candidates = []
        for uid, raw in _fetch(imap, ",".join(uids), HEADERS).items():
            headers = message_from_bytes(raw, policy=policy.compat32)
            lines = [*headers.get_all("To", []), *headers.get_all("Cc", [])]
            receivers = getaddresses([str(line) for line in lines])
            # Gmail's search also finds similar addresses, so this decides.
            if support_email not in {normalize_email(address) for _, address in receivers}:
                continue
            # Out-of-office replies and the like. Nobody waits for an answer to them.
            if str(headers.get("Auto-Submitted", "no")).strip().lower() != "no":
                continue
            candidates.append((_message_id(headers.get("Message-ID"), raw), uid))
        return candidates

    # --- sending ---

    def send(self, email: EmailMessage) -> None:
        """Return if Gmail took the email. Raise NotSent or MaybeSent otherwise."""
        smtp = self._connect_to_send()
        try:
            smtp.send_message(email)
        except smtplib.SMTPRecipientsRefused as error:
            raise _refused(*next(iter(error.recipients.values()))) from error
        except smtplib.SMTPResponseException as error:
            raise _refused(error.smtp_code, error.smtp_error) from error
        except smtplib.SMTPNotSupportedError as error:
            raise NotSent(f"Gmail can't send this: {error}", can_retry=False) from error
        except OSError as error:
            raise MaybeSent(f"The connection broke while sending: {error}") from error
        finally:
            _quit(smtp)

    def check_sending(self) -> None:
        """Raise NotSent if the sign-in doesn't work."""
        _quit(self._connect_to_send())

    def _connect_to_send(self) -> smtplib.SMTP_SSL:
        try:
            smtp = smtplib.SMTP_SSL(SMTP_HOST, context=self._tls, timeout=TIMEOUT_SECONDS)
        except OSError as error:  # every smtplib error is an OSError too
            raise NotSent(f"Gmail can't be reached: {error}", can_retry=True) from error
        try:
            smtp.login(self.address, self._password)
        except OSError as error:
            _quit(smtp)
            raise NotSent(f"Gmail refused the sign-in: {error}", can_retry=True) from error
        return smtp


def _quit(smtp: smtplib.SMTP_SSL) -> None:
    # The answer to the email itself has already arrived, so a problem here changes nothing.
    with suppress(OSError):
        smtp.quit()


def _refused(code: int, answer: bytes | str) -> NotSent:
    text = answer.decode(errors="replace") if isinstance(answer, bytes) else answer
    # 4xx means "try later" and 5xx means "never". The daily limit is a 5xx that ends by itself.
    return NotSent(f"Gmail refused the email: {code} {text}", code < 500 or "5.4.5" in text)


def _without_plus(address: str) -> str:
    name, _, domain = address.partition("@")
    name = name.partition("+")[0]
    if domain in ("gmail.com", "googlemail.com"):  # Gmail ignores dots
        name, domain = name.replace(".", ""), "gmail.com"
    return f"{name}@{domain}"


def _ok(answer: tuple[str, list]) -> list:
    status, data = answer
    if status != "OK":
        raise imaplib.IMAP4.error(f"Gmail answered {status}: {data}")
    return data


def _fetch(imap: imaplib.IMAP4_SSL, uids: str, what: str) -> dict[str, bytes]:
    # imaplib returns (description, bytes) pairs, with other pieces in between.
    parts = [part for part in _ok(imap.uid("FETCH", uids, f"({what})")) if isinstance(part, tuple)]
    return {re.search(rb"UID (\d+)", about)[1].decode(): raw for about, raw in parts}


def _message_id(value: object, raw: bytes) -> str:
    """The sender's ID for this email, or a fingerprint if it is missing or too long."""
    message_id = _clean(str(value or "")).strip()
    if 0 < len(message_id) <= 255:
        return message_id
    return f"sha256-{hashlib.sha256(raw).hexdigest()}"


def _read(message_id: str, raw: bytes) -> IncomingEmail:
    email = message_from_bytes(raw, policy=policy.default)
    [(_, sender)] = getaddresses([str(email["From"] or "")])[:1] or [("", "")]
    validate_email(sender, check_deliverability=False)
    part = email.get_body(preferencelist=("plain", "html"))
    text = ""
    if part is not None:
        try:
            text = part.get_content()
        except LookupError:  # an encoding that Python doesn't know
            text = part.get_payload(decode=True).decode("utf-8", "replace")
        if part.get_content_type() == "text/html":
            text = _html_to_text(text)
    return IncomingEmail(
        message_id=message_id,
        sender=normalize_email(sender),
        subject=_clean(str(email["Subject"] or ""))[:MAX_SUBJECT],
        text=_clean(text).strip()[:MAX_TEXT],
    )


def _clean(text: str) -> str:
    # PostgreSQL can't store NUL characters or bytes that are not valid text.
    return text.encode("utf-8", "replace").decode().replace("\x00", "")


class _TextOfHtml(HTMLParser):
    BLOCKS = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "blockquote"}
    HIDDEN = {"script", "style", "head", "title"}

    def __init__(self) -> None:
        super().__init__()
        self.pieces: list[str] = []
        self._hidden = 0

    def handle_starttag(self, tag: str, attrs: list) -> None:
        self._hidden += tag in self.HIDDEN
        if tag in self.BLOCKS:
            self.pieces.append("\n")

    def handle_endtag(self, tag: str) -> None:
        self._hidden = max(0, self._hidden - (tag in self.HIDDEN))

    def handle_data(self, data: str) -> None:
        if not self._hidden:
            self.pieces.append(re.sub(r"\s+", " ", data))


def _html_to_text(html: str) -> str:
    parser = _TextOfHtml()
    parser.feed(html)
    parser.close()
    lines = (line.strip() for line in "".join(parser.pieces).splitlines())
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
