from collections.abc import Callable
from dataclasses import dataclass
import math
import time
from typing import Any, Protocol

from fastapi import Depends, HTTPException, Request, status

from .config import settings


@dataclass(slots=True) # slots自动生成类的某些魔术方法，如：__repr__,__str__,__eq__等等
class RateLimitResult:
    allowed: bool
    retry_after: int = 0


class RateLimiter(Protocol):
    async def check(self, key: str) -> RateLimitResult: ...


class InMemoryFixedWindowLimiter:
    def __init__(
        self,
        max_attempts: int,
        window_seconds: int,
        clock: Callable[[], float] = time.monotonic, # [] 表示0参数
    ) -> None:
        self._max_attempts = max_attempts
        self._window_seconds = window_seconds
        self._clock = clock
        
        self._windows: dict[str, tuple[int, float]] = {}

    def _cleanup_expired(self, now: float) -> None:
        if len(self._windows) > 1024:
            expired_keys = [
                window_key
                for window_key, (_, window_end) in self._windows.items()
                if now >= window_end
            ]
            for window_key in expired_keys:
                del self._windows[window_key]

    async def check(self, key: str) -> RateLimitResult:
        now = self._clock()
        self._cleanup_expired(now)

        window = self._windows.get(key)

        # ① 从来没来过，或者上一轮窗口已经过期 → 重新开始记第 1 次！
        if window is None or now >= window[1]:
            self._windows[key] = (1, now + self._window_seconds)
            return RateLimitResult(allowed=True)

        attempt_count, window_end = window

        # ② 还在当前窗口内，且已经试满规定次数 → 直接拦住！
        if attempt_count >= self._max_attempts:
            retry_after = max(1, math.ceil(window_end - now))
            return RateLimitResult(allowed=False, retry_after=retry_after)

        # ③ 还在当前窗口内，还没满规定次数 → 次数 +1，到期时间保持不变！
        self._windows[key] = (attempt_count + 1, window_end)
        return RateLimitResult(allowed=True)

    def reset(self) -> None:
        self._windows.clear()


class RedisFixedWindowLimiter:
    # 原子固定窗口脚本：
    # 1. 只在 count == 1（本轮第 1 次）时执行 EXPIRE，给 key 上一个 window_seconds 秒的倒计时闹钟；
    # 2. 后续第 2、3... 次不会重设 EXPIRE，Redis 后台自动每秒递减并在归零后自动删 key；
    # 3. 因此 TTL 直接返回「当前剩余秒数」，不需要像内存版一样手动减 now。
    _LUA_SCRIPT: str = """
    local count = redis.call("INCR", KEYS[1])
    if count == 1 then
        redis.call("EXPIRE", KEYS[1], tonumber(ARGV[1]))
    end
    local ttl = redis.call("TTL", KEYS[1])
    return {count, ttl}
    """

    def __init__(
        self,
        redis_client: Any,
        max_attempts: int,
        window_seconds: int,
        fallback: RateLimiter | None = None,
    ) -> None:
        self._redis_client = redis_client
        self._max_attempts = max_attempts
        self._window_seconds = window_seconds
        self._fallback = fallback
        

    async def check(self, key: str) -> RateLimitResult:
        try:
            # eval(script, numkeys, *keys_and_args)：
            # numkeys=1 表示紧跟其后的 1 个参数进入 KEYS（KEYS[1]=key），其余进入 ARGV（ARGV[1]=window_seconds）
            count, ttl = await self._redis_client.eval(
                self._LUA_SCRIPT,
                1,                      # numkeys：告知 Redis 前 1 个参数是键名（Cluster 路由需要）
                key,                    # KEYS[1]
                self._window_seconds,   # ARGV[1]
            )
            # Redis TTL 可能返回非正数：-2（key 不存在）、-1（未设过期时间）、0（不足 1 秒）
            # 先转 int 再比较，异常/临界时回退为整窗口时长，避免响应头出现负数或 0
            remaining_seconds = int(ttl)
            if int(count) > self._max_attempts:
                retry_after = max(1, remaining_seconds if remaining_seconds > 0 else self._window_seconds)
                return RateLimitResult(allowed=False, retry_after=retry_after)
            return RateLimitResult(allowed=True)

        except Exception:
            if self._fallback is not None:
                return await self._fallback.check(key)
            # 无备胎时采用 fail-open：宁可暂时放行，也不让辅助限流故障拖垮主解锁业务
            return RateLimitResult(allowed=True)

def build_unlock_rate_limiter() -> RateLimiter:
    memory_limiter = InMemoryFixedWindowLimiter(settings.UNLOCK_RATE_LIMIT_MAX, settings.UNLOCK_RATE_LIMIT_WINDOW_SECONDS)
    redis_url = (settings.REDIS_URL or "").strip()
    if not redis_url:
        return memory_limiter

    try:
        import redis.asyncio as aioredis  # 延迟导入：没装 redis 包时优雅回退内存版
    except ImportError:
        return memory_limiter

    redis_client = aioredis.from_url(redis_url, decode_responses=True)
    return RedisFixedWindowLimiter(
        redis_client=redis_client,
        max_attempts=settings.UNLOCK_RATE_LIMIT_MAX,
        window_seconds=settings.UNLOCK_RATE_LIMIT_WINDOW_SECONDS,
        fallback=memory_limiter,
    )
    
_unlock_rate_limiter: RateLimiter | None = None
def get_unlock_rate_limiter() -> RateLimiter:
    global _unlock_rate_limiter
    if _unlock_rate_limiter is None:
        _unlock_rate_limiter = build_unlock_rate_limiter()
    return _unlock_rate_limiter


async def check_unlock_rate_limit(
    token: str,
    request: Request,
    limiter: RateLimiter = Depends(get_unlock_rate_limiter),
) -> None:
    client_ip = request.client.host if request.client else "unknown"
    rate_limit_key = f"unlock:{token}:{client_ip}"
    limit_result = await limiter.check(rate_limit_key)
    if limit_result.allowed:
        return
    raise HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=f"Too many unlock attempts. Please try again in {limit_result.retry_after} seconds.",
        headers={"Retry-After": str(limit_result.retry_after)},
    )
    
