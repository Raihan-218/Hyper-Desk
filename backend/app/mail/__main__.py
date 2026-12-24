"""The mail process. It fetches new emails, sends approved replies and retries what got stuck.

python -m app.mail            runs until you stop it
python -m app.mail --check    only tests the connection, without saving or sending anything
"""

import argparse
import logging
import sys
import time

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.drafting.recover import requeue_tickets
from app.mail.gmail import DAYS, Gmail
from app.mail.inbox import receive
from app.mail.outbox import send_due
from app.models import Workspace

logger = logging.getLogger("app.mail")

ROUND_SECONDS = 20


def our_workspaces(session: Session, gmail: Gmail) -> list[Workspace]:
    """The companies whose support address belongs to this Gmail account."""
    found = []
    for workspace in session.scalars(select(Workspace).where(Workspace.support_email.is_not(None))):
        if not gmail.owns(workspace.support_email):
            continue
        if gmail.may_read(workspace.support_email):
            found.append(workspace)
        else:
            logger.error(
                "%s is a plain Gmail address, so private emails would become tickets. Use an "
                "address with a plus, such as you+support@gmail.com.",
                workspace.support_email,
            )
    return found


def run_once(session: Session, gmail: Gmail | None) -> None:
    steps = [lambda: requeue_tickets(session)]
    if gmail:
        steps = [
            lambda: receive(session, gmail, our_workspaces(session, gmail)),
            lambda: send_due(session, gmail, our_workspaces(session, gmail)),
            *steps,
        ]
    for step in steps:
        try:
            step()
        except Exception:  # Gmail or Redis is down. The next round tries again.
            session.rollback()
            logger.exception("This step failed and will be tried again")


def check(session: Session, gmail: Gmail | None) -> None:
    if gmail is None:
        sys.exit("Set GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env first.")
    workspaces = our_workspaces(session, gmail)
    if not workspaces:
        sys.exit(f"No company has a support address in the mailbox of {gmail.address}.")
    for workspace in workspaces:
        ids: list[str] = []

        # Saying that every email is known already means that none of them is opened.
        def all_known(found: list[str], ids: list[str] = ids) -> set[str]:
            ids.extend(found)
            return set(found)

        gmail.new_emails(workspace.support_email, all_known)
        print(f"{workspace.support_email}: {len(ids)} emails in the last {DAYS} days")
    gmail.check_sending()
    print("Receiving and sending both work. Nothing was saved or sent.")


def main() -> None:
    parser = argparse.ArgumentParser(description="Receive and send emails.")
    parser.add_argument("--check", action="store_true", help="only test the connection")
    options = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    gmail = Gmail.from_settings()
    if options.check:
        with Session(get_engine()) as session:
            check(session, gmail)
        return
    if gmail is None:
        logger.warning("Gmail isn't set up, so no email is received or sent.")
    while True:
        with Session(get_engine()) as session:
            run_once(session, gmail)
        time.sleep(ROUND_SECONDS)


if __name__ == "__main__":
    main()
