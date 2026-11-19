"""Argon2 password hashes + a short-lived JWT in an HttpOnly cookie. Role checked per route."""

from datetime import UTC, datetime, timedelta
from typing import Annotated

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import Depends, Request, Response

from backend.config import Settings, get_settings
from backend.errors import ApiError
from backend.models import Account, Role, User
from backend.store import DB

_hasher = PasswordHasher()
ALGORITHM = "HS256"


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerificationError:
        return False


def issue_cookie(response: Response, user: User, settings: Settings) -> None:
    exp = datetime.now(UTC) + timedelta(minutes=settings.jwt_ttl_minutes)
    token = jwt.encode({"sub": user.id, "role": user.role, "exp": exp}, settings.jwt_secret, algorithm=ALGORITHM)
    response.set_cookie(
        settings.cookie_name,
        token,
        max_age=settings.jwt_ttl_minutes * 60,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="lax",
        path="/",
    )


def clear_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(settings.cookie_name, path="/", httponly=True, secure=settings.cookie_secure, samesite="lax")


def current_user(request: Request, settings: Annotated[Settings, Depends(get_settings)]) -> User:
    token = request.cookies.get(settings.cookie_name)
    if not token:
        raise ApiError(401, "unauthenticated", "Please log in.")
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM])
    except jwt.PyJWTError:
        raise ApiError(401, "unauthenticated", "Your session has expired. Please log in again.") from None
    with DB.tx() as s:
        user = s.users.get(claims.get("sub", ""))
    if user is None:
        raise ApiError(401, "unauthenticated", "Please log in.")
    return user


def require_role(role: Role):
    def dependency(user: Annotated[User, Depends(current_user)]) -> User:
        if user.role != role:
            raise ApiError(403, "forbidden", "Not allowed for this role.")
        return user

    return dependency


CustomerUser = Annotated[User, Depends(require_role("customer"))]
OpsUser = Annotated[User, Depends(require_role("ops"))]
AnyUser = Annotated[User, Depends(current_user)]


def own_account(s, user: User) -> Account:
    """Customers only ever see their own account; it is looked up from the JWT, never the URL."""
    account = s.account_for_user(user.id)
    if account is None:
        raise ApiError(404, "no_account", "No investment account for this user.")
    return account
