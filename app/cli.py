"""Owner management. Usage:

    python -m app.cli create-owner you@example.com
    python -m app.cli reset-2fa you@example.com
"""
import getpass
import sys

import qrcode
from sqlalchemy import select

from . import security
from .db import Base, SessionLocal, engine
from .models import Owner


def _show_totp(secret: str, email: str) -> None:
    uri = security.totp_uri(secret, email)
    print("\nScanne diesen QR-Code mit einer Authenticator-App (z. B. Aegis, 2FAS, Google Authenticator):\n")
    qr = qrcode.QRCode(border=1)
    qr.add_data(uri)
    qr.print_ascii(invert=True)
    print(f"\nOder manuell eingeben: {secret}\n")


def create_owner(email: str) -> None:
    Base.metadata.create_all(engine)
    email = email.strip().lower()
    with SessionLocal() as db:
        if db.scalar(select(Owner).where(Owner.email == email)):
            sys.exit("Owner existiert bereits.")
        pw = getpass.getpass("Passwort (min. 12 Zeichen): ")
        if len(pw) < 12 or pw != getpass.getpass("Passwort wiederholen: "):
            sys.exit("Passwort zu kurz oder stimmt nicht überein.")
        secret = security.new_totp_secret()
        db.add(Owner(email=email, password_hash=security.hash_password(pw),
                     totp_secret_enc=security.encrypt(secret)))
        db.commit()
    _show_totp(secret, email)


def reset_2fa(email: str) -> None:
    with SessionLocal() as db:
        owner = db.scalar(select(Owner).where(Owner.email == email.strip().lower()))
        if not owner:
            sys.exit("Owner nicht gefunden.")
        secret = security.new_totp_secret()
        owner.totp_secret_enc = security.encrypt(secret)
        db.commit()
    _show_totp(secret, email)


if __name__ == "__main__":
    if len(sys.argv) != 3 or sys.argv[1] not in ("create-owner", "reset-2fa"):
        sys.exit(__doc__)
    {"create-owner": create_owner, "reset-2fa": reset_2fa}[sys.argv[1]](sys.argv[2])
