from typing import Any

from fastapi import Depends, Request, Response

from . import auth, rate_limiter


def authenticated_user(
    request: Request,
    response: Response,
    current_user: dict[str, Any] = Depends(auth.get_current_user),
) -> dict[str, Any]:
    rate_limiter.enforce_api(request, response, str(current_user["user_id"]))
    return current_user


def chat_user(
    request: Request,
    response: Response,
    current_user: dict[str, Any] = Depends(authenticated_user),
) -> dict[str, Any]:
    rate_limiter.enforce_chat(request, response, str(current_user["user_id"]))
    return current_user
