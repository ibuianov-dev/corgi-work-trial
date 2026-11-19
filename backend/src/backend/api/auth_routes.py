from typing import Annotated

from fastapi import APIRouter, Depends, Response

from backend.api.schemas import LoginIn, UserOut
from backend.auth import AnyUser, clear_cookie, issue_cookie, verify_password
from backend.config import Settings, get_settings
from backend.errors import ApiError
from backend.store import DB

router = APIRouter(prefix="/api", tags=["auth"])


@router.post("/auth/login", response_model=UserOut)
def login(body: LoginIn, response: Response, settings: Annotated[Settings, Depends(get_settings)]) -> UserOut:
    with DB.tx() as s:
        user = s.user_by_email(body.email.strip().lower())
    if user is None or not verify_password(user.password_hash, body.password):
        raise ApiError(401, "invalid_credentials", "Wrong email or password.")
    issue_cookie(response, user, settings)
    return UserOut.model_validate(user)


@router.post("/auth/logout", status_code=204)
def logout(response: Response, settings: Annotated[Settings, Depends(get_settings)]) -> None:
    clear_cookie(response, settings)


@router.get("/me", response_model=UserOut)
def me(user: AnyUser) -> UserOut:
    return UserOut.model_validate(user)
