"""Signing in, and who may do what. Every route of the front end depends on one of these checks."""

import asyncio
import hashlib
import secrets
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated

from fastapi import Depends, HTTPException, Request, Response
from sqlalchemy import delete, select

from app.banks import NAMES
from app.config import Settings
from app.db import Sessions
from app.models import Bank, BankAccess, User, UserRole, UserSession

COOKIE = "session"
SESSION_LENGTH = timedelta(hours=12)  # one shift of an officer
MAX_FAILURES, FAILURES_WINDOW = 10, 300.0  # wrong passwords for one email, in seconds
SCRYPT = {"n": 2**14, "r": 8, "p": 1, "dklen": 32}


@dataclass(frozen=True)
class SignedIn:
    user: User
    bank: Bank | None


def sessions_of(request: Request) -> Sessions:
    return request.app.state.sessions


Db = Annotated[Sessions, Depends(sessions_of)]


# Passwords


async def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    return f"{salt.hex()}${(await _scrypt(password, salt)).hex()}"


async def is_password(password: str, stored: str) -> bool:
    salt, _, expected = stored.partition("$")
    return secrets.compare_digest(await _scrypt(password, bytes.fromhex(salt)), bytes.fromhex(expected))


async def _scrypt(password: str, salt: bytes) -> bytes:
    # Slow on purpose, so it runs beside the event loop: events must be answered within 5 seconds.
    return await asyncio.to_thread(hashlib.scrypt, password.encode(), salt=salt, **SCRYPT)


_NOBODY = f"{'00' * 16}${'00' * 32}"  # checked for unknown emails, so that they take as long as known ones


class Guard:
    """Stops somebody who tries many passwords for one email."""

    def __init__(self) -> None:
        self._failures: defaultdict[str, deque[float]] = defaultdict(deque)

    def check(self, email: str) -> None:
        failures = self._failures[email]
        while failures and failures[0] < time.monotonic() - FAILURES_WINDOW:
            failures.popleft()
        if len(failures) >= MAX_FAILURES:
            raise HTTPException(429, "Too many wrong passwords. Wait five minutes and try again.")

    def failed(self, email: str) -> None:
        self._failures[email].append(time.monotonic())


# Sessions


async def sign_in(db: Sessions, guard: Guard, email: str, password: str) -> tuple[User, str]:
    guard.check(email)
    async with db() as session:
        user = await session.scalar(select(User).where(User.email == email))
    is_right = await is_password(password, user.password_hash if user else _NOBODY)
    if user is None or not is_right:
        guard.failed(email)
        raise HTTPException(401, "The email or the password is wrong.")
    token = secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    async with db.begin() as session:
        await session.execute(delete(UserSession).where(UserSession.expires_at < now))
        session.add(UserSession(token_hash=_hash(token), user_id=user.id, expires_at=now + SESSION_LENGTH))
    return user, token


async def sign_out(db: Sessions, request: Request) -> None:
    async with db.begin() as session:
        await session.execute(delete(UserSession).where(UserSession.token_hash == _hash(_token(request))))


def set_cookie(request: Request, response: Response, token: str) -> None:
    is_https = "https" in (request.url.scheme, request.headers.get("x-forwarded-proto"))
    response.set_cookie(
        COOKIE, token, max_age=int(SESSION_LENGTH.total_seconds()), httponly=True, secure=is_https, samesite="lax"
    )


def _token(request: Request) -> str:
    return request.cookies.get(COOKIE, "")


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


# Checks


def same_site(request: Request) -> None:
    """Another website must not be able to act with the officer's cookie."""
    if request.method != "GET" and request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        raise HTTPException(403, "This request came from another website.")


async def signed_in(request: Request, db: Db) -> SignedIn:
    """Reads the database every time, so that a suspension counts from the next click."""
    query = (
        select(User, Bank)
        .join(UserSession, UserSession.user_id == User.id)
        .outerjoin(Bank, Bank.id == User.bank_id)
        .where(UserSession.token_hash == _hash(_token(request)), UserSession.expires_at > datetime.now(UTC))
    )
    async with db() as session:
        found = (await session.execute(query)).one_or_none()
    if found is None:
        raise HTTPException(401, "Please sign in.")
    return SignedIn(*found)


async def admin(who: Annotated[SignedIn, Depends(signed_in)]) -> User:
    if who.user.role != UserRole.ADMIN:
        raise HTTPException(403, "Only the Golden Hour team can see this.")
    return who.user


@dataclass(frozen=True)
class Officer:
    """A fraud officer whose bank is approved right now."""

    bank: str
    name: str


async def officer(who: Annotated[SignedIn, Depends(signed_in)]) -> Officer:
    if who.user.role != UserRole.OFFICER or who.bank is None:
        raise HTTPException(403, "Only bank officers can see this.")
    if who.bank.access != BankAccess.APPROVED:
        raise HTTPException(403, f"{NAMES[who.bank.id]} has no access to the portal at the moment.")
    return Officer(who.bank.id, who.user.name)


async def create_admin(db: Sessions, settings: Settings) -> bool:
    """The admin comes from the settings, so that nobody can sign up as one."""
    email, password = settings.admin_email.strip().lower(), settings.admin_password.get_secret_value()
    if not email or not password:
        return False
    async with db.begin() as session:
        user = await session.scalar(select(User).where(User.role == UserRole.ADMIN))
        if user is None:
            user = User(name="Golden Hour", role=UserRole.ADMIN, email=email, password_hash="")
            session.add(user)
        elif user.email == email and await is_password(password, user.password_hash):
            return True
        else:
            await session.execute(delete(UserSession).where(UserSession.user_id == user.id))
        user.email, user.password_hash = email, await hash_password(password)
    return True
