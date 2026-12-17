import hashlib
import secrets
from datetime import datetime, timezone
from typing import Any

from authlib.integrations.starlette_client import OAuth
from fastapi import HTTPException, Request, Response
from fastapi.responses import RedirectResponse

from . import rate_limiter, redis_store
from .config import (
    ACCESS_TOKEN_COOKIE_NAME,
    ACCESS_TOKEN_TTL_SECONDS,
    AUTH_FAMILY_ABSOLUTE_TTL_SECONDS,
    DEV_AUTH_ENABLED,
    GOOGLE_CLIENT_ID,
    GOOGLE_CLIENT_SECRET,
    GOOGLE_REDIRECT_URI,
    REFRESH_TOKEN_COOKIE_NAME,
    REFRESH_TOKEN_TTL_SECONDS,
    SESSION_COOKIE_NAME,
    SESSION_COOKIE_SAMESITE,
    SESSION_COOKIE_SECURE,
)

oauth = OAuth()
oauth.register(
    name="google",
    client_id=GOOGLE_CLIENT_ID,
    client_secret=GOOGLE_CLIENT_SECRET,
    server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
    client_kwargs={"scope": "openid email profile"},
)


def _require_google_config() -> None:
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        raise HTTPException(
            status_code=500,
            detail=(
                "Google OAuth is not configured. Set GOOGLE_CLIENT_ID and "
                "GOOGLE_CLIENT_SECRET in your environment."
            ),
        )


def _user_id_from_google_sub(sub: str) -> str:
    digest = hashlib.sha256(sub.encode("utf-8")).hexdigest()[:32]
    return f"google_{digest}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _extract_access_token(request: Request) -> str | None:
    auth_header = request.headers.get("Authorization", "")
    if auth_header.lower().startswith("bearer "):
        return auth_header[7:].strip()
    return request.cookies.get(ACCESS_TOKEN_COOKIE_NAME)


def _public_user(data: dict[str, Any]) -> dict[str, Any]:
    return {
        "user_id": data.get("user_id"),
        "email": data.get("email"),
        "name": data.get("name"),
        "auth": data.get("auth"),
    }


def _set_cookie(response: Response, name: str, value: str, max_age: int) -> None:
    response.set_cookie(
        name,
        value,
        max_age=max_age,
        httponly=True,
        secure=SESSION_COOKIE_SECURE,
        samesite=SESSION_COOKIE_SAMESITE,
        path="/",
    )


def clear_auth_cookies(response: Response) -> None:
    for name in (ACCESS_TOKEN_COOKIE_NAME, REFRESH_TOKEN_COOKIE_NAME, SESSION_COOKIE_NAME):
        response.delete_cookie(
            name,
            path="/",
            secure=SESSION_COOKIE_SECURE,
            samesite=SESSION_COOKIE_SAMESITE,
            httponly=True,
        )


def set_auth_cookies(response: Response, tokens: dict[str, str]) -> None:
    _set_cookie(
        response,
        ACCESS_TOKEN_COOKIE_NAME,
        tokens["access_token"],
        ACCESS_TOKEN_TTL_SECONDS,
    )
    _set_cookie(
        response,
        REFRESH_TOKEN_COOKIE_NAME,
        tokens["refresh_token"],
        REFRESH_TOKEN_TTL_SECONDS,
    )
    response.delete_cookie(
        SESSION_COOKIE_NAME,
        path="/",
        secure=SESSION_COOKIE_SECURE,
        samesite=SESSION_COOKIE_SAMESITE,
        httponly=True,
    )


def _remaining_family_ttl(family: dict[str, Any] | None) -> int:
    if not family or not family.get("created_at"):
        return AUTH_FAMILY_ABSOLUTE_TTL_SECONDS

    try:
        created_at = datetime.fromisoformat(family["created_at"])
        elapsed = int((datetime.now(timezone.utc) - created_at).total_seconds())
        return max(1, AUTH_FAMILY_ABSOLUTE_TTL_SECONDS - elapsed)
    except Exception:
        return AUTH_FAMILY_ABSOLUTE_TTL_SECONDS


def issue_tokens(
    user_data: dict[str, Any],
    family_id: str | None = None,
) -> dict[str, str]:
    family_id = family_id or redis_store.new_auth_family(str(user_data["user_id"]))
    family = redis_store.get_auth_family(family_id)

    if not family or family.get("revoked"):
        raise HTTPException(status_code=401, detail="Auth session has been revoked.")

    if family.get("user_id") != user_data["user_id"]:
        raise HTTPException(status_code=401, detail="Invalid auth session owner.")

    access_token, access_hash = redis_store.new_token()
    refresh_token, refresh_hash = redis_store.new_token()
    issued_at = _now()

    base_data = {
        "user_id": user_data.get("user_id"),
        "email": user_data.get("email"),
        "name": user_data.get("name"),
        "auth": user_data.get("auth", "app"),
    }

    redis_store.save_access_token(
        access_hash,
        {
            **base_data,
            "family_id": family_id,
            "token_type": "access",
            "issued_at": issued_at,
        },
    )
    redis_store.save_refresh_token(
        refresh_hash,
        {
            **base_data,
            "family_id": family_id,
            "token_type": "refresh",
            "issued_at": issued_at,
        },
    )

    family.update(
        {
            **base_data,
            "family_id": family_id,
            "current_access_hash": access_hash,
            "current_refresh_hash": refresh_hash,
            "revoked": False,
            "updated_at": issued_at,
        }
    )
    redis_store.save_auth_family(
        family_id,
        family,
        ttl_seconds=_remaining_family_ttl(family),
    )

    return {
        **base_data,
        "family_id": family_id,
        "access_token": access_token,
        "refresh_token": refresh_token,
    }


def _revoke_family(family_id: str) -> None:
    family = redis_store.get_auth_family(family_id)
    if not family:
        return

    family["revoked"] = True
    if family.get("current_access_hash"):
        redis_store.delete_access_token(family["current_access_hash"])
    if family.get("current_refresh_hash"):
        redis_store.delete_refresh_token(family["current_refresh_hash"])

    redis_store.save_auth_family(
        family_id,
        family,
        ttl_seconds=_remaining_family_ttl(family),
    )


def refresh_access_token(request: Request, response: Response) -> dict[str, Any]:
    refresh_token = request.cookies.get(REFRESH_TOKEN_COOKIE_NAME)
    if not refresh_token:
        raise HTTPException(status_code=401, detail="Missing refresh token.")

    presented_refresh_hash = _hash_token(refresh_token)

    used_family_id = redis_store.get_used_refresh_family(presented_refresh_hash)
    if used_family_id:
        # The token was already rotated. Its replay means the family is compromised.
        _revoke_family(used_family_id)
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token reuse detected.")

    refresh_data = redis_store.get_refresh_token(presented_refresh_hash)
    if not refresh_data:
        raise HTTPException(status_code=401, detail="Invalid or expired refresh token.")

    family_id = refresh_data.get("family_id")
    family = redis_store.get_auth_family(family_id) if family_id else None
    if not family or family.get("revoked"):
        redis_store.delete_refresh_token(presented_refresh_hash)
        raise HTTPException(status_code=401, detail="Auth session has been revoked.")

    if family.get("current_refresh_hash") != presented_refresh_hash:
        # Older/copied refresh token from a still-live family.
        _revoke_family(family_id)
        clear_auth_cookies(response)
        raise HTTPException(status_code=401, detail="Refresh token reuse detected.")

    user_data = _public_user(refresh_data)

    if family.get("current_access_hash"):
        redis_store.delete_access_token(family["current_access_hash"])
    redis_store.mark_refresh_token_used(presented_refresh_hash, family_id)
    redis_store.delete_refresh_token(presented_refresh_hash)

    tokens = issue_tokens(user_data, family_id=family_id)
    set_auth_cookies(response, tokens)
    return user_data


def get_current_user(request: Request, response: Response) -> dict[str, Any]:
    access_token = _extract_access_token(request)
    if access_token:
        access_hash = _hash_token(access_token)
        data = redis_store.get_access_token(access_hash)
        if data:
            return _public_user(data)

    if DEV_AUTH_ENABLED:
        dev_user_id = (request.headers.get("X-User-Id") or "").strip()
        if dev_user_id and len(dev_user_id) <= 128:
            return {
                "user_id": dev_user_id,
                "email": None,
                "name": None,
                "auth": "dev-header",
            }

    if request.cookies.get(REFRESH_TOKEN_COOKIE_NAME):
        rate_limiter.enforce_refresh_from_auth(request)
        return refresh_access_token(request, response)

    raise HTTPException(status_code=401, detail="Not authenticated.")


async def google_login(request: Request) -> Response:
    _require_google_config()

    state = secrets.token_urlsafe(32)
    redis_store.save_oauth_state(state)

    return await oauth.google.authorize_redirect(
        request,
        GOOGLE_REDIRECT_URI,
        state=state,
    )


async def google_callback(request: Request) -> Response:
    _require_google_config()

    state = request.query_params.get("state")
    if not state or not redis_store.consume_oauth_state(state):
        raise HTTPException(status_code=400, detail="Invalid or expired OAuth state.")

    error = request.query_params.get("error")
    if error:
        raise HTTPException(status_code=400, detail=f"Google OAuth error: {error}")

    token = await oauth.google.authorize_access_token(request)

    userinfo = token.get("userinfo")
    if not userinfo:
        response = await oauth.google.get(
            "https://openidconnect.googleapis.com/v1/userinfo",
            token=token,
        )
        userinfo = response.json()

    sub = userinfo.get("sub") if isinstance(userinfo, dict) else None
    if not sub:
        raise HTTPException(status_code=400, detail="Google did not return a user id.")

    tokens = issue_tokens(
        {
            "user_id": _user_id_from_google_sub(str(sub)),
            "email": userinfo.get("email"),
            "name": userinfo.get("name"),
            "auth": "google",
        }
    )

    redirect_response = RedirectResponse(url="/me")
    set_auth_cookies(redirect_response, tokens)
    return redirect_response


def logout(request: Request, response: Response) -> dict[str, str]:
    family_ids: set[str] = set()

    access_token = _extract_access_token(request)
    if access_token:
        access_hash = _hash_token(access_token)
        access_data = redis_store.get_access_token(access_hash)
        if access_data:
            if access_data.get("family_id"):
                family_ids.add(access_data["family_id"])
            redis_store.delete_access_token(access_hash)

    refresh_token = request.cookies.get(REFRESH_TOKEN_COOKIE_NAME)
    if refresh_token:
        refresh_hash = _hash_token(refresh_token)
        refresh_data = redis_store.get_refresh_token(refresh_hash)
        if refresh_data:
            if refresh_data.get("family_id"):
                family_ids.add(refresh_data["family_id"])
            redis_store.delete_refresh_token(refresh_hash)

    for family_id in family_ids:
        family = redis_store.get_auth_family(family_id)
        if not family:
            continue
        family["revoked"] = True
        if family.get("current_access_hash"):
            redis_store.delete_access_token(family["current_access_hash"])
        if family.get("current_refresh_hash"):
            redis_store.delete_refresh_token(family["current_refresh_hash"])
        redis_store.save_auth_family(
            family_id,
            family,
            ttl_seconds=_remaining_family_ttl(family),
        )

    clear_auth_cookies(response)
    return {"status": "logged out"}
