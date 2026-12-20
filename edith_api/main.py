from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from fastapi import Depends, FastAPI, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

from . import auth, rate_limiter, redis_store
from .deps import authenticated_user, chat_user
from .config import (
    MODEL,
    SESSION_COOKIE_SAMESITE,
    SESSION_COOKIE_SECURE,
    SESSION_SECRET,
    SESSION_TTL_SECONDS,
)
from .orchestrator import process_message
from reminder_checker import get_reminders, start_reminder_checker


def _on_reminder_fire(user_id: str, reminder_id: int, title: str, message: str) -> None:
    redis_store.add_reminder_event(
        user_id,
        {
            "id": reminder_id,
            "title": title,
            "message": message,
            "fired_at": datetime.now().isoformat(timespec="seconds"),
        },
    )


@asynccontextmanager
async def lifespan(_: FastAPI):
    start_reminder_checker(on_fire=_on_reminder_fire)
    yield


app = FastAPI(title="Edith Agent API", version="0.5.0", lifespan=lifespan)

app.add_middleware(
    SessionMiddleware,
    secret_key=SESSION_SECRET,
    session_cookie="edith_oauth_session",
    same_site=SESSION_COOKIE_SAMESITE,
    https_only=SESSION_COOKIE_SECURE,
    max_age=SESSION_TTL_SECONDS,
)


class ChatRequest(BaseModel):
    message: str = Field(min_length=1, max_length=8000)


class ChatResponse(BaseModel):
    reply: str
    user_id: str
    tool_calls: int


class NewSessionResponse(BaseModel):
    status: str
    user_id: str


class FactsResponse(BaseModel):
    facts: dict[str, str]


class ReminderItem(BaseModel):
    id: int
    title: str
    message: str
    remind_at: str
    repeat_type: str
    enabled: bool


class RemindersResponse(BaseModel):
    reminders: list[ReminderItem]


class ReminderEventsResponse(BaseModel):
    events: list[dict[str, Any]]


@app.get("/")
def root() -> dict[str, str]:
    return {
        "name": "Edith Agent API",
        "login": "/auth/google/login",
        "docs": "/docs",
    }


@app.get("/health")
def health() -> dict[str, Any]:
    try:
        redis_store.client.ping()
        redis_status = "ok"
    except Exception as exc:
        redis_status = f"error: {exc}"
    return {"status": "ok", "redis": redis_status}


@app.get("/auth/google/login")
async def google_login(request: Request, response: Response) -> Response:
    rate_limiter.enforce_auth(request, response)
    return await auth.google_login(request)


@app.get("/auth/google/callback")
async def google_callback(request: Request) -> Response:
    return await auth.google_callback(request)


@app.post("/auth/refresh")
def refresh(request: Request, response: Response) -> dict[str, Any]:
    rate_limiter.enforce_refresh(request, response)
    user = auth.refresh_access_token(request, response)
    return {"status": "refreshed", "user_id": user["user_id"]}


@app.post("/logout")
def logout(request: Request, response: Response) -> Response:
    rate_limiter.enforce_auth(request, response)
    auth.logout(request, response)
    response.status_code = 200
    response.body = b'{"status":"logged out"}'
    response.headers["content-type"] = "application/json"
    return response


@app.get("/me")
def me(current_user: dict[str, Any] = Depends(authenticated_user)) -> dict[str, Any]:
    return current_user


@app.post("/chat", response_model=ChatResponse)
def chat(
    body: ChatRequest,
    current_user: dict[str, Any] = Depends(chat_user),
) -> ChatResponse:
    user_id = current_user["user_id"]
    reply, tool_calls = process_message(user_id, body.message)
    return ChatResponse(reply=reply, user_id=user_id, tool_calls=tool_calls)


@app.post("/new-session", response_model=NewSessionResponse)
def new_session(
    current_user: dict[str, Any] = Depends(authenticated_user),
) -> NewSessionResponse:
    user_id = current_user["user_id"]
    redis_store.clear_messages(user_id)
    return NewSessionResponse(status="new session started", user_id=user_id)


@app.get("/facts", response_model=FactsResponse)
def get_user_facts(
    current_user: dict[str, Any] = Depends(authenticated_user),
) -> FactsResponse:
    user_id = current_user["user_id"]
    return FactsResponse(facts=redis_store.load_facts(user_id))


@app.get("/reminders", response_model=RemindersResponse)
def list_user_reminders(
    current_user: dict[str, Any] = Depends(authenticated_user),
) -> RemindersResponse:
    user_id = current_user["user_id"]
    return RemindersResponse(reminders=get_reminders(user_id=user_id))


@app.get("/reminder-events", response_model=ReminderEventsResponse)
def get_user_reminder_events(
    limit: int = 20,
    current_user: dict[str, Any] = Depends(authenticated_user),
) -> ReminderEventsResponse:
    user_id = current_user["user_id"]
    return ReminderEventsResponse(
        events=redis_store.load_reminder_events(user_id, limit=limit)
    )


@app.delete("/reminder-events")
def clear_user_reminder_events(
    current_user: dict[str, Any] = Depends(authenticated_user),
) -> dict[str, str]:
    user_id = current_user["user_id"]
    redis_store.clear_reminder_events(user_id)
    return {"status": "reminder events cleared"}


@app.get("/v1/models")
def list_models() -> dict[str, Any]:
    return {
        "object": "list",
        "data": [
            {
                "id": MODEL,
                "object": "model",
                "owned_by": "edith",
            }
        ],
    }
