import os
import tempfile

from cryptography.fernet import Fernet

_db = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
os.environ.update({
    "SECRET_KEY": "test-secret",
    "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
    "DATABASE_URL": f"sqlite:///{_db.name}",
    "COOKIE_SECURE": "false",
    "BASE_URL": "https://felix.example",
    "META_APP_ID": "123", "META_APP_SECRET": "metasecret",
    "THREADS_APP_ID": "456", "THREADS_APP_SECRET": "threadssecret",
    "X_CLIENT_ID": "xid", "X_CLIENT_SECRET": "xsecret",
    "LINKEDIN_CLIENT_ID": "lid", "LINKEDIN_CLIENT_SECRET": "lsecret",
    "AGENT_API_TOKEN": "agent-token",
    "DATA_DIR": tempfile.mkdtemp(prefix="felix-data-"),
})

import pyotp  # noqa: E402
import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app import security  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Owner  # noqa: E402

TOTP_SECRET = pyotp.random_base32()
PASSWORD = "correct horse battery"


@pytest.fixture(autouse=True)
def fresh_db():
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with SessionLocal() as db:
        db.add(Owner(email="owner@example.com", password_hash=security.hash_password(PASSWORD),
                     totp_secret_enc=security.encrypt(TOTP_SECRET)))
        db.commit()
    app.state.provider_factory = lambda cls: cls(__import__("app.config").config.settings)
    yield


@pytest.fixture
def client():
    return TestClient(app, follow_redirects=False)


def csrf_of(client) -> str:
    import re
    html = client.get("/admin/login").text
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


@pytest.fixture
def logged_in(client):
    token = csrf_of(client)
    r = client.post("/admin/login", data={"email": "owner@example.com", "password": PASSWORD, "csrf": token})
    assert r.headers["location"] == "/admin/2fa"
    r = client.post("/admin/2fa", data={"code": pyotp.TOTP(TOTP_SECRET).now(), "csrf": token})
    assert r.headers["location"] == "/admin"
    client.csrf = page_csrf(client)
    return client


def page_csrf(client) -> str:
    import re
    return re.search(r'name="csrf" value="([^"]+)"', client.get("/admin").text).group(1)
