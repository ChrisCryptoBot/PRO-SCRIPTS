from __future__ import annotations

from typing import Generator

from fastapi import Depends, Header, HTTPException, Request, status
from sqlalchemy.orm import Session

from .config import CloudSettings
from .models import User
from .security import decode_access_token


def get_settings(request: Request) -> CloudSettings:
    return request.app.state.settings


def get_db(request: Request) -> Generator[Session, None, None]:
    SessionLocal = request.app.state.SessionLocal
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def get_current_user(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
    settings: CloudSettings = Depends(get_settings),
) -> User:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "AUTH_REQUIRED", "message": "Missing bearer authentication token."},
        )
    token = authorization.split(" ", 1)[1].strip()
    claims = decode_access_token(token, settings.jwt_secret)
    user_id = str(claims.get("sub") or "")
    user = db.get(User, user_id)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail={"code": "USER_NOT_FOUND", "message": "Authenticated user no longer exists."},
        )
    return user
