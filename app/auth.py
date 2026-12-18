from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends
from fastapi.security import OAuth2PasswordBearer

from app import repository
from app.errors import APIError
from app.models import User
from app.security import decode_access_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/auth/login", auto_error=False)


def _unauthorized(code: str, detail: str) -> APIError:
    return APIError(401, code, detail, headers={"WWW-Authenticate": "Bearer"})


def get_current_user(token: Annotated[str | None, Depends(oauth2_scheme)]) -> User:
    if token is None:
        raise _unauthorized("not_authenticated", "Not authenticated")
    try:
        payload = decode_access_token(token)
        user_id = UUID(payload["sub"])
    except jwt.ExpiredSignatureError:
        raise _unauthorized("token_expired", "Token has expired") from None
    except (jwt.InvalidTokenError, ValueError):
        raise _unauthorized("invalid_token", "Invalid token") from None

    user = repository.get_user_by_id(user_id)
    if user is None:
        raise _unauthorized("invalid_token", "Invalid token")
    if not user.is_active:
        raise APIError(403, "account_disabled", "Account is disabled")
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]


def require_admin(user: CurrentUser) -> User:
    if user.role != "admin":
        raise APIError(403, "admin_required", "Admin access required")
    return user


AdminUser = Annotated[User, Depends(require_admin)]