"""基于 Redis 的原子登录失败计数；不在键中暴露邮箱或来源地址。"""

from dataclasses import dataclass
from hashlib import sha256
from typing import Any


class LoginRateLimitUnavailable(RuntimeError):
    """限流依赖不可用时由 HTTP 边界转换为 503。"""


@dataclass(frozen=True)
class LoginRateLimitDecision:
    blocked: bool
    retry_after_seconds: int = 0


_CHECK_SCRIPT = """
local ttl = redis.call('TTL', KEYS[1])
if ttl > 0 then return ttl end
return 0
"""

_FAILURE_SCRIPT = """
local count = redis.call('INCR', KEYS[1])
if count == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
if count >= tonumber(ARGV[2]) then
  redis.call('SET', KEYS[2], '1', 'EX', ARGV[3])
  redis.call('DEL', KEYS[1])
  return tonumber(ARGV[3])
end
return 0
"""


class RedisLoginRateLimiter:
    """固定窗口失败计数加锁定窗口；Lua 保证并发请求不会丢计数。"""

    def __init__(self, redis: Any, *, attempts: int, window_seconds: int, lock_seconds: int):
        self._redis = redis
        self._attempts = attempts
        self._window_seconds = window_seconds
        self._lock_seconds = lock_seconds

    @staticmethod
    def subject(email: str, client_address: str) -> str:
        normalized = f"{email.strip().casefold()}\n{client_address.strip()}".encode()
        return sha256(normalized).hexdigest()

    @staticmethod
    def _keys(subject: str) -> tuple[str, str]:
        return (f"forgeagent:auth:failures:{subject}", f"forgeagent:auth:lock:{subject}")

    async def check(self, subject: str) -> LoginRateLimitDecision:
        _, lock_key = self._keys(subject)
        try:
            ttl = int(await self._redis.eval(_CHECK_SCRIPT, 1, lock_key))
        except Exception as exc:
            raise LoginRateLimitUnavailable from exc
        return LoginRateLimitDecision(ttl > 0, max(ttl, 0))

    async def record_failure(self, subject: str) -> LoginRateLimitDecision:
        failures_key, lock_key = self._keys(subject)
        try:
            ttl = int(
                await self._redis.eval(
                    _FAILURE_SCRIPT,
                    2,
                    failures_key,
                    lock_key,
                    self._window_seconds,
                    self._attempts,
                    self._lock_seconds,
                )
            )
        except Exception as exc:
            raise LoginRateLimitUnavailable from exc
        return LoginRateLimitDecision(ttl > 0, max(ttl, 0))

    async def clear(self, subject: str) -> None:
        try:
            await self._redis.delete(*self._keys(subject))
        except Exception as exc:
            raise LoginRateLimitUnavailable from exc


__all__ = [
    "LoginRateLimitDecision",
    "LoginRateLimitUnavailable",
    "RedisLoginRateLimiter",
]
