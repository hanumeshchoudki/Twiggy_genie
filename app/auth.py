import hashlib
import hmac
import os
import secrets
from datetime import timedelta

from sqlalchemy.orm import Session

from .models import ApiToken, User
from .db import now

COMMON_PASSWORDS = {"password", "password1", "password123", "12345678", "123456789", "qwerty123", "qwertyui", "welcome1", "letmein1", "abc12345"}
DUMMY_PASSWORD_HASH = None


def password_policy_error(password: str, email: str = "") -> str | None:
    if not isinstance(password, str) or len(password) < 8:
        return "Password must be at least 8 characters."
    if len(password) > 100:
        return "Password must be at most 100 characters."
    if not any(c.isalpha() for c in password):
        return "Password must include at least one letter."
    if not any(c.isdigit() for c in password):
        return "Password must include at least one digit."
    if email and password.strip().lower() == email.strip().lower():
        return "Password must not equal the email address."
    if password.strip().lower() in COMMON_PASSWORDS:
        return "Choose a less common password."
    return None


def dummy_password_hash() -> str:
    global DUMMY_PASSWORD_HASH
    if DUMMY_PASSWORD_HASH is None:
        DUMMY_PASSWORD_HASH = hash_password("DummyTimingValue1!")
    return DUMMY_PASSWORD_HASH


def hash_password(pw: str) -> str:
    salt = os.urandom(16)
    h = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1)
    return f"scrypt${salt.hex()}${h.hex()}"


def verify_password(pw: str, stored: str) -> bool:
    try:
        _, salt, h = stored.split("$")
        calc = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1)
        return hmac.compare_digest(calc.hex(), h)
    except Exception:
        return False


def _digest(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def issue_token(db: Session, user: User, kind: str = "session") -> str:
    raw = "tw_" + secrets.token_urlsafe(32)
    db.add(ApiToken(token_hash=_digest(raw), user_id=user.id, kind=kind))
    db.flush()
    return raw


def user_from_token(db: Session, raw: str | None) -> User | None:
    if not raw:
        return None
    if raw.lower().startswith("bearer "):
        raw = raw[7:]
    t = db.query(ApiToken).filter(ApiToken.token_hash == _digest(raw.strip())).first()
    if not t:
        return None
    if t.kind != "eval" and t.created_at < now() - timedelta(days=7):
        db.delete(t)
        db.flush()
        return None
    return db.get(User, t.user_id)
