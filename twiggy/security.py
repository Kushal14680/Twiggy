import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert

from .db import Session, now
from .models import Credential, RateBucket, User

COOKIE = "twiggy_session"
SESSION_TTL = timedelta(days=7)
MCP_TTL = timedelta(days=30)
EVAL_TTL = timedelta(hours=6)
passwords = PasswordHasher()
DUMMY_PASSWORD = passwords.hash(secrets.token_urlsafe(24))


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def create_user(db, profile, email=None, password_hash=None, expires_at=None):
    user = User(
        id=str(uuid4()),
        **profile.model_dump(),
        email=email,
        password_hash=password_hash,
        expires_at=expires_at,
    )
    db.add(user)
    db.flush()
    return user


def issue(db, user, kind, ttl):
    token = secrets.token_urlsafe(32)
    expires = now() + ttl
    if user.expires_at:
        expires = min(expires, user.expires_at)
    db.add(Credential(digest=digest(token), user_id=user.id, kind=kind, expires_at=expires))
    return token


def identity(token, kind):
    if not token or len(token) > 128:
        return None
    with Session() as db:
        return db.scalar(
            select(User.id)
            .join(Credential, Credential.user_id == User.id)
            .where(
                Credential.digest == digest(token),
                Credential.kind == kind,
                Credential.expires_at > now(),
                (User.expires_at.is_(None) | (User.expires_at > now())),
            )
        )


def revoke(token, kind):
    if token:
        with Session.begin() as db:
            db.execute(delete(Credential).where(Credential.digest == digest(token), Credential.kind == kind))


def login(db, email, password):
    user = db.scalar(select(User).where(User.email == email))
    stored = user.password_hash if user and user.password_hash else DUMMY_PASSWORD
    try:
        passwords.verify(stored, password)
    except VerificationError:
        return None
    if user and user.password_hash:
        if passwords.check_needs_rehash(stored):
            db.execute(update(User).where(User.id == user.id).values(password_hash=passwords.hash(password)))
        return user
    return None


def rate_allowed(scope, key, maximum, seconds=3600):
    timestamp = int(now().timestamp())
    bucket = timestamp // seconds
    identifier = digest(f"{scope}:{key}:{bucket}")
    statement = insert(RateBucket).values(
        key=identifier, count=1, expires_at=datetime.fromtimestamp((bucket + 1) * seconds, UTC)
    )
    with Session.begin() as db:
        count = db.scalar(
            statement.on_conflict_do_update(
                index_elements=[RateBucket.key],
                set_={"count": RateBucket.count + 1},
                where=RateBucket.count < maximum,
            ).returning(RateBucket.count)
        )
    return count is not None
