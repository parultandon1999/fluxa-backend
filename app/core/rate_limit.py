import time
from collections import defaultdict, deque
from typing import Deque, Dict, Optional

from app.core.errors import FluxaError


class RateLimiter:
    """Sliding-window rate limiter with optional Redis backend and in-memory fallback."""

    def __init__(self, redis_url: str = "") -> None:
        self._redis_url = redis_url.strip()
        self._redis = None
        self._buckets: Dict[str, Deque[float]] = defaultdict(deque)

    async def init(self) -> None:
        if not self._redis_url:
            return
        try:
            import redis.asyncio as aioredis  # type: ignore

            client = aioredis.from_url(self._redis_url, decode_responses=True)
            await client.ping()
            self._redis = client
        except Exception:
            self._redis = None

    async def close(self) -> None:
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    async def check(self, key: str, limit: int, window_seconds: int = 60) -> None:
        if limit <= 0:
            return

        if self._redis is not None:
            try:
                now_bucket = int(time.time() // window_seconds)
                redis_key = f"fluxa:rl:{key}:{now_bucket}"
                count = await self._redis.incr(redis_key)
                if count == 1:
                    await self._redis.expire(redis_key, window_seconds + 2)
                if count > limit:
                    raise FluxaError(
                        code="RATE_LIMITED",
                        message="Too many requests. Please wait a moment and try again.",
                        status_code=429,
                        recovery=f"Limit is {limit} requests per {window_seconds}s.",
                    )
                return
            except FluxaError:
                raise
            except Exception:
                # Fall through to in-memory limiter if Redis hiccups
                pass

        now = time.monotonic()
        bucket = self._buckets[key]
        cutoff = now - window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= limit:
            raise FluxaError(
                code="RATE_LIMITED",
                message="Too many requests. Please wait a moment and try again.",
                status_code=429,
                recovery=f"Limit is {limit} requests per {window_seconds}s.",
            )
        bucket.append(now)


_limiter: Optional[RateLimiter] = None


def get_rate_limiter() -> RateLimiter:
    global _limiter
    if _limiter is None:
        _limiter = RateLimiter()
    return _limiter


def set_rate_limiter(limiter: RateLimiter) -> None:
    global _limiter
    _limiter = limiter
