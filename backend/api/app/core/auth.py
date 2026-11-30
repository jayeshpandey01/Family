"""Authentication dependencies with JWT/JWKS verification and gated dev-header fallback."""

from dataclasses import dataclass
from uuid import UUID

import jwt
from fastapi import Header, HTTPException, WebSocket, status
from jwt import PyJWKClient

from app.core.config import get_settings


@dataclass(frozen=True)
class CurrentUser:
    """Authenticated caller identity."""

    user_id: UUID


def verify_bearer_token(token: str) -> CurrentUser:
    """Verify a JWT Bearer token using HS256 secret or JWKS endpoint."""
    settings = get_settings()
    options: dict[str, bool] = {"verify_aud": bool(settings.JWT_AUDIENCE)}
    decode_kwargs: dict[str, object] = {
        "algorithms": [settings.JWT_ALGORITHM],
        "options": options,
    }
    if settings.JWT_AUDIENCE:
        decode_kwargs["audience"] = settings.JWT_AUDIENCE
    if settings.JWT_ISSUER:
        decode_kwargs["issuer"] = settings.JWT_ISSUER

    try:
        if settings.JWT_JWKS_URL:
            jwk_client = PyJWKClient(settings.JWT_JWKS_URL)
            signing_key = jwk_client.get_signing_key_from_jwt(token).key
            payload = jwt.decode(token, signing_key, **decode_kwargs)
        elif settings.JWT_SECRET:
            payload = jwt.decode(token, settings.JWT_SECRET, **decode_kwargs)
        else:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="JWT verification is not configured",
            )
    except HTTPException:
        raise
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=f"Invalid bearer token: {exc}",
        ) from exc

    sub = payload.get("sub")
    if not sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token missing 'sub' claim",
        )
    try:
        return CurrentUser(user_id=UUID(str(sub)))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Bearer token 'sub' is not a valid UUID",
        ) from exc


def _resolve_auth(authorization: str | None, x_user_id: str | None) -> CurrentUser:
    settings = get_settings()
    if authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
        return verify_bearer_token(token)

    if settings.AUTH_MODE == "jwt":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization Bearer token",
        )

    if settings.ENVIRONMENT != "development":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Dev header authentication is disabled outside development",
        )

    if not x_user_id:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-User-Id header",
        )
    try:
        return CurrentUser(user_id=UUID(x_user_id))
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid X-User-Id UUID",
        ) from exc


async def get_current_user(
    authorization: str | None = Header(default=None, alias="Authorization"),
    x_user_id: str | None = Header(default=None, alias="X-User-Id"),
) -> CurrentUser:
    """Extract and validate caller identity via JWT Bearer or gated X-User-Id dev fallback."""
    return _resolve_auth(authorization, x_user_id)


def authenticate_websocket_user(websocket: WebSocket) -> UUID:
    """Authenticate a WebSocket connection via Bearer/token query param or dev user_id."""
    auth_header = websocket.headers.get("authorization")
    token_param = websocket.query_params.get("token")
    if not auth_header and token_param:
        auth_header = f"Bearer {token_param}"
    raw_user = websocket.headers.get("x-user-id") or websocket.query_params.get("user_id")
    return _resolve_auth(auth_header, raw_user).user_id
