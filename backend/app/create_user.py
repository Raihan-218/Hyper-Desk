"""Create a user, and their workspace if it doesn't exist yet.

python -m app.create_user --workspace "Acme" --email you@example.com --role admin

Add --support-email help@acme.example to set the address that Acme's customers write to.
"""

import argparse
import getpass
import sys

from email_validator import EmailNotValidError, validate_email
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db import get_engine
from app.models import Role, User, Workspace
from app.security import hash_password, normalize_email

MIN_PASSWORD = 10
MAX_PASSWORD = 128


def create_user(
    session: Session,
    workspace: str,
    email: str,
    password: str,
    role: Role,
    support_email: str | None = None,
) -> User:
    """Raise ValueError with a readable message if the details can't be used."""
    if not workspace.strip():
        raise ValueError("The workspace needs a name.")
    if not MIN_PASSWORD <= len(password) <= MAX_PASSWORD:
        raise ValueError(f"Use a password of {MIN_PASSWORD} to {MAX_PASSWORD} characters.")
    try:
        for address in filter(None, [email, support_email]):
            validate_email(address, check_deliverability=False)
    except EmailNotValidError as error:
        raise ValueError(str(error)) from error

    email = normalize_email(email)
    if session.scalar(select(User).where(User.email == email)):
        raise ValueError(f"{email} already has an account.")

    owner = session.scalar(select(Workspace).where(Workspace.name == workspace.strip()))
    if owner is None:
        owner = Workspace(name=workspace.strip())
    if support_email:
        support_email = normalize_email(support_email)
        taken = select(Workspace).where(Workspace.support_email == support_email)
        if session.scalar(taken) not in (None, owner):
            raise ValueError(f"{support_email} belongs to another workspace.")
        owner.support_email = support_email
    user = User(workspace=owner, email=email, password_hash=hash_password(password), role=role)
    session.add(user)
    session.commit()
    return user


def main() -> None:
    parser = argparse.ArgumentParser(description="Create a HyperDesk user.")
    parser.add_argument("--workspace", required=True, help="company name")
    parser.add_argument("--email", required=True)
    parser.add_argument("--role", choices=[r.value for r in Role], default=Role.agent.value)
    parser.add_argument("--support-email", help="the address customers write to")
    args = parser.parse_args()

    password = getpass.getpass("Password: ")
    if password != getpass.getpass("Repeat password: "):
        sys.exit("The passwords don't match.")
    with Session(get_engine()) as session:
        try:
            user = create_user(
                session, args.workspace, args.email, password, Role(args.role), args.support_email
            )
        except ValueError as error:
            sys.exit(str(error))
        print(f"Created {user.role} {user.email} in {user.workspace.name}.")


if __name__ == "__main__":
    main()
