import hashlib
import logging
import time
import uuid
from dataclasses import dataclass

from fastapi import HTTPException, Request, Response

from . import redis_store
from .config import (
    RATE_LIMIT_API_PER_HOUR,
    RATE_LIMIT_API_PER_MINUTE,
    RATE_LIMIT_AUTH_PER_HOUR,
    RATE_LIMIT_AUTH_PER_MINUTE,
    RATE_LIMIT_CHAT_PER_HOUR,
    RATE_LIMIT_CHAT_IP_PER_HOUR,
    RATE_LIMIT_CHAT_IP_PER_MINUTE,
    RATE_LIMIT_CHAT_PER_MINUTE,
    RATE_LIMIT_ENABLED,
    RATE_LIMIT_GLOBAL_IP_PER_MINUTE,
    RATE_LIMIT_REFRESH_PER_HOUR,
    RATE_LIMIT_REFRESH_PER_MINUTE,
    TRUST_PROXY_HEADERS,
)

logger = logging.getLogger(__name__)

MINUTE_MS = 60_000
HOUR_MS = 3_600_000


@dataclass(frozen=True)
class Rule:
    name: str
    identity: str
    limit: int
    window_ms: int


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset: int
    retry_after: int


# Atomic sliding-window check across all supplied rules.
# First pass: reject before consuming anything if any window is full.
# Second pass: consume one event in every window.
_LUA_SCRIPT = """
local now = tonumber(ARGV[1])
local rule_count = tonumber(ARGV[2])
local member_prefix = ARGV[3]

local best_limit = 0
local best_remaining = 0
local best_reset = 0
local best_ratio = 1e9

for i = 0, rule_count - 1 do
    local key = KEYS[i + 1]
    local limit = tonumber(ARGV[4 + i * 2])
    local window = tonumber(ARGV[5 + i * 2])

    redis.call('ZREMRANGEBYSCORE', key, 0, now - window)
    local used = tonumber(redis.call('ZCARD', key))

    if used >= limit then
        local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
        local oldest_score = now
        if oldest[2] then
            oldest_score = tonumber(oldest[2])
        end
        local retry = math.max(1, math.ceil((oldest_score + window - now) / 1000))
        return {
            0,
            retry,
            limit,
            0,
            math.ceil((oldest_score + window) / 1000)
        }
    end
end

for i = 0, rule_count - 1 do
    local key = KEYS[i + 1]
    local limit = tonumber(ARGV[4 + i * 2])
    local window = tonumber(ARGV[5 + i * 2])
    local member = member_prefix .. '-' .. i

    redis.call('ZADD', key, now, member)
    redis.call('PEXPIRE', key, window + 1000)

    local used = tonumber(redis.call('ZCARD', key))
    local remaining = math.max(0, limit - used)
    local ratio = remaining / limit

    if ratio < best_ratio then
        best_ratio = ratio
        best_limit = limit
        best_remaining = remaining
        best_reset = math.ceil((now + window) / 1000)
    end
end

return {1, 0, best_limit, best_remaining, best_reset}
"""


def client_ip(request: Request) -> str:
    if TRUST_PROXY_HEADERS:
        forwarded_for = request.headers.get("x-forwarded-for", "")
        for candidate in forwarded_for.split(","):
            candidate = candidate.strip()
            if candidate:
                return candidate

        real_ip = (request.headers.get("x-real-ip") or "").strip()
        if real_ip:
            return real_ip

    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _rule_key(rule: Rule) -> str:
    raw = f"{rule.name}:{rule.identity}:{rule.window_ms}".encode("utf-8")
    return f"ratelimit:{hashlib.sha256(raw).hexdigest()}"


def _check(rules: list[Rule]) -> RateLimitResult | None:
    if not RATE_LIMIT_ENABLED or not rules:
        return None

    now_ms = time.time_ns() // 1_000_000
    member_prefix = f"{time.time_ns()}-{uuid.uuid4().hex}"

    keys = [_rule_key(rule) for rule in rules]
    args: list[int | str] = [now_ms, len(rules), member_prefix]
    for rule in rules:
        args.extend([max(1, int(rule.limit)), int(rule.window_ms)])

    try:
        raw = redis_store.client.eval(_LUA_SCRIPT, len(keys), *keys, *args)
    except Exception:
        logger.exception("Redis rate limit check failed; allowing request")
        return None

    if not raw or len(raw) < 5:
        return None

    return RateLimitResult(
        allowed=int(raw[0]) == 1,
        retry_after=max(1, int(raw[1])),
        limit=int(raw[2]),
        remaining=max(0, int(raw[3])),
        reset=int(raw[4]),
    )


def _set_headers(response: Response | None, result: RateLimitResult) -> None:
    if response is None:
        return
    response.headers["X-RateLimit-Limit"] = str(result.limit)
    response.headers["X-RateLimit-Remaining"] = str(result.remaining)
    response.headers["X-RateLimit-Reset"] = str(result.reset)


def enforce(rules: list[Rule], response: Response | None = None) -> RateLimitResult | None:
    result = _check(rules)
    if result is None:
        return None

    if result.allowed:
        _set_headers(response, result)
        return result

    headers = {
        "Retry-After": str(result.retry_after),
        "X-RateLimit-Limit": str(result.limit),
        "X-RateLimit-Remaining": "0",
        "X-RateLimit-Reset": str(result.reset),
    }
    raise HTTPException(
        status_code=429,
        detail=f"Rate limit exceeded. Retry after {result.retry_after} seconds.",
        headers=headers,
    )


def enforce_api(request: Request, response: Response, user_id: str) -> None:
    ip = client_ip(request)
    enforce(
        [
            Rule("api_user_min", user_id, RATE_LIMIT_API_PER_MINUTE, MINUTE_MS),
            Rule("api_user_hour", user_id, RATE_LIMIT_API_PER_HOUR, HOUR_MS),
            Rule("api_ip_min", ip, RATE_LIMIT_GLOBAL_IP_PER_MINUTE, MINUTE_MS),
        ],
        response,
    )


def enforce_chat(request: Request, response: Response, user_id: str) -> None:
    ip = client_ip(request)
    enforce(
        [
            Rule("chat_user_min", user_id, RATE_LIMIT_CHAT_PER_MINUTE, MINUTE_MS),
            Rule("chat_user_hour", user_id, RATE_LIMIT_CHAT_PER_HOUR, HOUR_MS),
            Rule("chat_ip_min", ip, RATE_LIMIT_CHAT_IP_PER_MINUTE, MINUTE_MS),
            Rule("chat_ip_hour", ip, RATE_LIMIT_CHAT_IP_PER_HOUR, HOUR_MS),
        ],
        response,
    )


def _enforce_auth(request: Request, response: Response | None) -> None:
    ip = client_ip(request)
    enforce(
        [
            Rule("auth_ip_min", ip, RATE_LIMIT_AUTH_PER_MINUTE, MINUTE_MS),
            Rule("auth_ip_hour", ip, RATE_LIMIT_AUTH_PER_HOUR, HOUR_MS),
        ],
        response,
    )


def _enforce_refresh(request: Request, response: Response | None) -> None:
    ip = client_ip(request)
    enforce(
        [
            Rule("refresh_ip_min", ip, RATE_LIMIT_REFRESH_PER_MINUTE, MINUTE_MS),
            Rule("refresh_ip_hour", ip, RATE_LIMIT_REFRESH_PER_HOUR, HOUR_MS),
        ],
        response,
    )


def enforce_auth(request: Request, response: Response) -> None:
    _enforce_auth(request, response)


def enforce_refresh(request: Request, response: Response) -> None:
    _enforce_refresh(request, response)


def enforce_refresh_from_auth(request: Request) -> None:
    _enforce_refresh(request, None)
