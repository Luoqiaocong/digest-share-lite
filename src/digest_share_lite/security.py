import hashlib
import hmac
import secrets
import time

import anyio
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError



_password_hasher = PasswordHasher()


def generate_share_token() -> str:
    return secrets.token_urlsafe(32)


async def hash_password(password: str) -> str:
    # Argon2 哈希是耗时同步计算（~70ms），用 anyio.to_thread.run_sync 丢到后台线程池执行
    # 避免阻塞 FastAPI 主事件循环（等价于标准库 asyncio.to_thread / loop.run_in_executor(None, ...)）
    # argon2-cffi 底层为 C 扩展，计算时会主动释放 GIL，因此线程池即可并行，无需上进程池
    # 注意传的是函数本身 _password_hasher.hash（不加括号），由工作线程负责调用
    return await anyio.to_thread.run_sync(_password_hasher.hash, password)


async def verify_password(password: str, password_hash: str) -> bool:
    try:
        # 同样卸载到线程池校验密码，防止慢哈希卡住并发请求
        return await anyio.to_thread.run_sync(_password_hasher.verify, password_hash, password)
    except (Argon2Error, InvalidHashError):
        return False


def issue_unlock_ticket(
    token: str,
    password_hash: str,
    secret: str,
    ttl_seconds: int,
) -> str:
    expires_at = int(time.time()) + ttl_seconds
    password_fingerprint = hashlib.sha256(password_hash.encode()).hexdigest()[:16]
    payload = f"{token}:{password_fingerprint}:{expires_at}"
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{expires_at}.{signature}"


def verify_unlock_ticket(
    ticket: str | None,
    token: str,
    password_hash: str,
    secret: str,
) -> bool:
    if not ticket:
        return False
    parts = ticket.split(".")
    if len(parts) != 2:
        return False
    expires_at_str, signature = parts
    try:
        expires_at = int(expires_at_str)
    except ValueError:
        return False
    if expires_at <= int(time.time()):
        return False
    password_fingerprint = hashlib.sha256(password_hash.encode()).hexdigest()[:16]
    payload = f"{token}:{password_fingerprint}:{expires_at}"
    expected_signature = hmac.new(
        secret.encode(),
        payload.encode(),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(signature, expected_signature)
        