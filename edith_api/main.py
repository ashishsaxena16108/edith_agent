from typing import Any

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import redis_store
from .orchestrator import process_message
from .config import MODEL

app = FastAPI(title="Edith Agent API", version="0.1.0")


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


def _get_user_id(x_user_id: str | None) -> str:
    if not x_user_id:
        raise HTTPException(
            status_code=401,
            detail="X-User-Id header is required until Google SSO is added.",
        )
    user_id = x_user_id.strip()
    if not user_id or len(user_id) > 128:
        raise HTTPException(status_code=400, detail="Invalid user id.")
    return user_id


@app.get("/health")
def health() -> dict[str, Any]:
    try:
        redis_store.client.ping()
        redis_status = "ok"
    except Exception as exc:
        redis_status = f"error: {exc}"
    return {"status": "ok", "redis": redis_status}


@app.post("/chat", response_model=ChatResponse)
def chat(
    request: ChatRequest,
    x_user_id: str | None = Header(default=None),
) -> ChatResponse:
    user_id = _get_user_id(x_user_id)
    reply, tool_calls = process_message(user_id, request.message)
    return ChatResponse(reply=reply, user_id=user_id, tool_calls=tool_calls)


@app.post("/new-session", response_model=NewSessionResponse)
def new_session(x_user_id: str | None = Header(default=None)) -> NewSessionResponse:
    user_id = _get_user_id(x_user_id)
    redis_store.clear_messages(user_id)
    return NewSessionResponse(status="new session started", user_id=user_id)


@app.get("/facts", response_model=FactsResponse)
def get_user_facts(x_user_id: str | None = Header(default=None)) -> FactsResponse:
    user_id = _get_user_id(x_user_id)
    return FactsResponse(facts=redis_store.load_facts(user_id))

@app.get("/v1/models")
def list_models() -> dict:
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
