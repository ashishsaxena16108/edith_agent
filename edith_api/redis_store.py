import hashlib
import json
import secrets
import uuid
from datetime import datetime, timezone
from typing import Any

import redis

from .config import (
    ACCESS_TOKEN_TTL_SECONDS,
    AUTH_FAMILY_ABSOLUTE_TTL_SECONDS,
    FACTS_TTL_SECONDS,
    MESSAGE_TTL_SECONDS,
    OAUTH_STATE_TTL_SECONDS,
    REDIS_URL,
    REFRESH_TOKEN_TTL_SECONDS,
    REMINDER_EVENT_LIMIT,
    REMINDER_EVENT_TTL_SECONDS,
)

client = redis.Redis.from_url(REDIS_URL, decode_responses=True)

MESSAGES_KEY = "user:{user_id}:messages"
FACTS_KEY = "user:{user_id}:facts"
OAUTH_STATE_KEY = "oauth:state:{state}"
REMINDER_EVENTS_KEY = "user:{user_id}:reminder_events"
ACCESS_TOKEN_KEY = "auth:access:{token_hash}"
REFRESH_TOKEN_KEY = "auth:refresh:{token_hash}"
AUTH_FAMILY_KEY = "auth:family:{family_id}"
USED_REFRESH_KEY = "auth:used_refresh:{token_hash}"


def _messages_key(user_id: str) -> str:
    return MESSAGES_KEY.format(user_id=user_id)


def _facts_key(user_id: str) -> str:
    return FACTS_KEY.format(user_id=user_id)


def load_messages(user_id: str) -> list[dict[str, Any]]:
    raw = client.get(_messages_key(user_id))
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except json.JSONDecodeError:
        return []


def save_messages(
    user_id: str,
    messages: list[dict[str, Any]],
    ttl_seconds: int = MESSAGE_TTL_SECONDS,
) -> None:
    client.set(
        _messages_key(user_id),
        json.dumps(messages, ensure_ascii=False),
        ex=ttl_seconds,
    )


def clear_messages(user_id: str) -> None:
    client.delete(_messages_key(user_id))


def load_facts(user_id: str) -> dict[str, str]:
    raw = client.get(_facts_key(user_id))
    if not raw:
        return {}
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        return {}


def save_facts(
    user_id: str,
    facts: dict[str, str],
    ttl_seconds: int = FACTS_TTL_SECONDS,
) -> None:
    client.set(
        _facts_key(user_id),
        json.dumps(facts, ensure_ascii=False),
        ex=ttl_seconds,
    )


def clear_facts(user_id: str) -> None:
    client.delete(_facts_key(user_id))


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def new_token() -> tuple[str, str]:
    token = secrets.token_urlsafe(48)
    return token, hash_token(token)


def _access_key(token_hash: str) -> str:
    return ACCESS_TOKEN_KEY.format(token_hash=token_hash)


def _refresh_key(token_hash: str) -> str:
    return REFRESH_TOKEN_KEY.format(token_hash=token_hash)


def _family_key(family_id: str) -> str:
    return AUTH_FAMILY_KEY.format(family_id=family_id)


def save_access_token(token_hash: str, data: dict[str, Any]) -> None:
    client.set(
        _access_key(token_hash),
        json.dumps(data, ensure_ascii=False),
        ex=ACCESS_TOKEN_TTL_SECONDS,
    )


def get_access_token(token_hash: str) -> dict[str, Any] | None:
    raw = client.get(_access_key(token_hash))
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def delete_access_token(token_hash: str) -> None:
    client.delete(_access_key(token_hash))


def save_refresh_token(token_hash: str, data: dict[str, Any]) -> None:
    client.set(
        _refresh_key(token_hash),
        json.dumps(data, ensure_ascii=False),
        ex=REFRESH_TOKEN_TTL_SECONDS,
    )


def get_refresh_token(token_hash: str) -> dict[str, Any] | None:
    raw = client.get(_refresh_key(token_hash))
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def delete_refresh_token(token_hash: str) -> None:
    client.delete(_refresh_key(token_hash))


def _used_refresh_key(token_hash: str) -> str:
    return USED_REFRESH_KEY.format(token_hash=token_hash)


def mark_refresh_token_used(token_hash: str, family_id: str) -> None:
    client.set(
        _used_refresh_key(token_hash),
        family_id,
        ex=AUTH_FAMILY_ABSOLUTE_TTL_SECONDS,
    )


def get_used_refresh_family(token_hash: str) -> str | None:
    return client.get(_used_refresh_key(token_hash))


def new_auth_family(user_id: str) -> str:
    family_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc).isoformat()
    client.set(
        _family_key(family_id),
        json.dumps(
            {
                "family_id": family_id,
                "user_id": user_id,
                "created_at": now,
                "revoked": False,
                "current_access_hash": None,
                "current_refresh_hash": None,
            }
        ),
        ex=AUTH_FAMILY_ABSOLUTE_TTL_SECONDS,
    )
    return family_id


def get_auth_family(family_id: str) -> dict[str, Any] | None:
    raw = client.get(_family_key(family_id))
    if not raw:
        return None
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else None
    except json.JSONDecodeError:
        return None


def save_auth_family(
    family_id: str,
    data: dict[str, Any],
    ttl_seconds: int | None = None,
) -> None:
    client.set(
        _family_key(family_id),
        json.dumps(data, ensure_ascii=False),
        ex=ttl_seconds or AUTH_FAMILY_ABSOLUTE_TTL_SECONDS,
    )


def delete_auth_family(family_id: str) -> None:
    client.delete(_family_key(family_id))


def save_oauth_state(state: str) -> None:
    client.set(
        OAUTH_STATE_KEY.format(state=state),
        "1",
        ex=OAUTH_STATE_TTL_SECONDS,
    )


def consume_oauth_state(state: str) -> bool:
    return client.getdel(OAUTH_STATE_KEY.format(state=state)) is not None


def _reminder_events_key(user_id: str) -> str:
    return REMINDER_EVENTS_KEY.format(user_id=user_id)


def add_reminder_event(user_id: str, event: dict[str, Any]) -> None:
    key = _reminder_events_key(user_id)
    pipeline = client.pipeline()
    pipeline.rpush(key, json.dumps(event, ensure_ascii=False))
    pipeline.ltrim(key, -REMINDER_EVENT_LIMIT, -1)
    pipeline.expire(key, REMINDER_EVENT_TTL_SECONDS)
    pipeline.execute()


def load_reminder_events(user_id: str, limit: int = 20) -> list[dict[str, Any]]:
    limit = max(1, min(int(limit), REMINDER_EVENT_LIMIT))
    raw_items = client.lrange(_reminder_events_key(user_id), -limit, -1)

    events: list[dict[str, Any]] = []
    for raw in raw_items:
        try:
            item = json.loads(raw)
            if isinstance(item, dict):
                events.append(item)
        except json.JSONDecodeError:
            continue
    return events


def clear_reminder_events(user_id: str) -> None:
    client.delete(_reminder_events_key(user_id))
