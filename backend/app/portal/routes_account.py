"""Sign-up, sign-in and sign-out."""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr, StringConstraints
from sqlalchemy.exc import IntegrityError

from app.banks import NAMES
from app.models import Bank, User, UserRole
from app.portal.auth import Db, Guard, SignedIn, hash_password, set_cookie, sign_in, sign_out, signed_in

router = APIRouter()
guard = Guard()

Email = Annotated[
    str, StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=200)
]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]


class SignUp(BaseModel):
    bank: Literal["BCB", "DOEL", "NEON", "OHB", "SKY"]
    name: Name
    email: Email
    password: SecretStr = Field(min_length=10, max_length=200)


class SignIn(BaseModel):
    email: Email
    password: SecretStr = Field(max_length=200)


@router.post("/sign-up", status_code=201)
async def post_sign_up(body: SignUp, request: Request, response: Response, db: Db) -> dict[str, Any]:
    """One account for each bank. Nobody can join a bank that is approved already."""
    password = body.password.get_secret_value()
    password_hash = await hash_password(password)
    try:
        async with db.begin() as session:
            session.add(Bank(id=body.bank))
            await session.flush()
            session.add(
                User(
                    email=body.email, name=body.name, role=UserRole.OFFICER, bank_id=body.bank,
                    password_hash=password_hash,
                )
            )  # fmt: skip
    except IntegrityError as error:
        if "users_email" in str(error.orig):
            raise HTTPException(409, "This email already has an account. Sign in instead.") from None
        raise HTTPException(409, f"{NAMES[body.bank]} already has an account. Ask the officer who made it.") from None
    return await _start(body.email, password, request, response, db)


@router.post("/sign-in")
async def post_sign_in(body: SignIn, request: Request, response: Response, db: Db) -> dict[str, Any]:
    return await _start(body.email, body.password.get_secret_value(), request, response, db)


async def _start(email: str, password: str, request: Request, response: Response, db: Db) -> dict[str, Any]:
    user, token = await sign_in(db, guard, email, password)
    set_cookie(request, response, token)
    async with db() as session:
        bank = await session.get(Bank, user.bank_id) if user.bank_id else None
    return _me(SignedIn(user, bank))


@router.post("/sign-out")
async def post_sign_out(request: Request, response: Response, db: Db) -> dict[str, bool]:
    await sign_out(db, request)
    response.delete_cookie("session")
    return {"ok": True}


@router.get("/me")
async def get_me(who: Annotated[SignedIn, Depends(signed_in)]) -> dict[str, Any]:
    """Open to a bank that waits or is suspended, because its page must say so."""
    return _me(who)


def _me(who: SignedIn) -> dict[str, Any]:
    bank = {"id": who.bank.id, "name": NAMES[who.bank.id], "access": who.bank.access} if who.bank else None
    return {"name": who.user.name, "role": who.user.role, "bank": bank}
