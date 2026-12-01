import json
from typing import Any

import redis

from .config import FACTS_TTL_SECONDS, MESSAGE_TTL_SECONDS, REDIS_URL

client = redis.Redis.from_url(REDIS_URL, decode_responses=True)

MESSAGES_KEY = "user:{user_id}:messages"
FACTS_KEY = "user:{user_id}:facts"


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
