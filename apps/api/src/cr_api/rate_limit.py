"""Atomic Redis sliding-window rate limits shared by API routes."""

from hashlib import sha256
from secrets import token_urlsafe

from redis.asyncio import Redis

SLIDING_WINDOW = """
local now_parts = redis.call('TIME')
local now_ms = (tonumber(now_parts[1]) * 1000) + math.floor(tonumber(now_parts[2]) / 1000)
local window_ms = tonumber(ARGV[1])
local limit = tonumber(ARGV[2])
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now_ms - window_ms)
local count = redis.call('ZCARD', KEYS[1])
if count >= limit then
  local oldest = redis.call('ZRANGE', KEYS[1], 0, 0, 'WITHSCORES')
  local retry_ms = tonumber(oldest[2]) + window_ms - now_ms
  if retry_ms < 1 then retry_ms = 1 end
  return {0, retry_ms}
end
redis.call('ZADD', KEYS[1], now_ms, ARGV[3])
redis.call('PEXPIRE', KEYS[1], window_ms)
return {1, 0}
"""


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: int):
        super().__init__("Rate limit exceeded")
        self.retry_after = retry_after


def hashed_key(prefix: str, subject: str) -> str:
    return f"{prefix}:{sha256(subject.encode()).hexdigest()}"


async def enforce_sliding_window(redis: Redis, key: str, limit: int, window_seconds: int) -> None:
    allowed, retry_after_ms = await redis.eval(
        SLIDING_WINDOW, 1, key, window_seconds * 1000, limit, token_urlsafe(16)
    )
    if int(allowed) != 1:
        raise RateLimitExceeded(max(1, (int(retry_after_ms) + 999) // 1000))
