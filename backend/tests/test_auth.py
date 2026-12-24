import uuid
from datetime import UTC, datetime, timedelta

import jwt
import pytest
from sqlalchemy import func, select

from app.config import get_settings
from app.create_user import create_user
from app.models import Role, Workspace
from app.security import create_access_token
from tests.conftest import PASSWORD


def login(client, email="agent@example.com", password=PASSWORD):
    return client.post("/auth/login", json={"email": email, "password": password})


def me(client, token):
    return client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})


def test_health(client):
    assert client.get("/health").json() == {"status": "ok"}


@pytest.mark.parametrize("email", ["agent@example.com", "AGENT@example.COM"])
def test_login_then_me(client, user, email):
    response = login(client, email=email)
    assert response.status_code == 200
    body = me(client, response.json()["access_token"]).json()
    assert body == {
        "id": str(user.id),
        "email": "agent@example.com",
        "role": "agent",
        "workspace_id": str(user.workspace_id),
        "workspace_name": "Acme",
    }


def test_wrong_password_and_unknown_email_look_the_same(client, user):
    wrong = login(client, password="not the password")
    unknown = login(client, email="nobody@example.com")
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


def test_unknown_email_fails_even_with_the_dummy_password(client):
    assert login(client, password="no account has this password").status_code == 401


def test_me_needs_a_token(client):
    response = client.get("/auth/me")
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"


def test_bad_tokens_are_rejected(client, user):
    secret = get_settings().jwt_secret
    later = datetime.now(UTC) + timedelta(hours=1)
    earlier = datetime.now(UTC) - timedelta(seconds=1)
    subject = str(user.id)
    bad = {
        "garbage": "not.a.token",
        "other secret": jwt.encode({"sub": subject, "exp": later}, "x" * 32, algorithm="HS256"),
        "expired": jwt.encode({"sub": subject, "exp": earlier}, secret, algorithm="HS256"),
        "never expires": jwt.encode({"sub": subject}, secret, algorithm="HS256"),
        "unsigned": jwt.encode({"sub": subject, "exp": later}, None, algorithm="none"),
        "not a user id": jwt.encode({"sub": "admin", "exp": later}, secret, algorithm="HS256"),
        "unknown user": create_access_token(uuid.uuid4()),
    }
    assert {name: me(client, token).status_code for name, token in bad.items()} == {
        name: 401 for name in bad
    }


def test_deleted_user_is_locked_out(client, session, user):
    token = login(client).json()["access_token"]
    session.delete(user)
    session.commit()
    assert me(client, token).status_code == 401


def test_password_is_stored_as_a_hash(user):
    assert user.password_hash.startswith("$argon2id$")


def test_second_user_joins_the_same_workspace(session, user):
    second = create_user(session, "Acme", "admin@example.com", PASSWORD, Role.admin)
    assert second.workspace_id == user.workspace_id
    assert session.scalar(select(func.count()).select_from(Workspace)) == 1


@pytest.mark.parametrize(
    ("email", "password"),
    [("AGENT@example.com", PASSWORD), ("new@example.com", "short"), ("not an email", PASSWORD)],
)
def test_create_user_refuses_bad_details(session, user, email, password):
    with pytest.raises(ValueError):
        create_user(session, "Acme", email, password, Role.agent)
