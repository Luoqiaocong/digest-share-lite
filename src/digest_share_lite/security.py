import hashlib
import hmac
import secrets
import time

import anyio
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError



_ph = PasswordHasher()

def generate_share_token()->str:
    return secrets.token_urlsafe(32)

async def hash_password(password: str) -> str:
    # Argon2 哈希是耗时同步计算（~70ms），用 anyio.to_thread.run_sync 丢到后台线程池执行
    # 避免阻塞 FastAPI 主事件循环（等价于标准库 asyncio.to_thread / loop.run_in_executor(None, ...)）
    # argon2-cffi 底层为 C 扩展，计算时会主动释放 GIL，因此线程池即可并行，无需上进程池
    # 注意传的是函数本身 _ph.hash（不加括号），由工作线程负责调用
    return await anyio.to_thread.run_sync(_ph.hash, password)


async def verify_password(password: str, hashed_password: str) -> bool:
    try:
        # 同样卸载到线程池校验密码，防止慢哈希卡住并发请求
        return await anyio.to_thread.run_sync(_ph.verify, hashed_password, password)
    except (Argon2Error, InvalidHashError):
        return False


def issue_ticket(token: str, password_hash: str, secret: str, ttl_seconds: int) -> str:
    exp = int(time.time()) + ttl_seconds
    pwd_fp = hashlib.sha256(password_hash.encode()).hexdigest()[:16]
    sig = hmac.new(secret.encode(), f"{token}:{pwd_fp}:{exp}".encode(), hashlib.sha256).hexdigest()
    return f"{exp}.{sig}"


def verify_ticket(ticket: str | None, token: str, password_hash: str, secret: str) -> bool:
    if not ticket:
        return False
    parts = ticket.split(".")
    if len(parts) != 2:
        return False
    exp_str, sig = parts
    try:
        exp = int(exp_str)
    except ValueError:
        return False
    if exp <= int(time.time()):
        return False
    pwd_fp = hashlib.sha256(password_hash.encode()).hexdigest()[:16]
    expected_sig = hmac.new(
        secret.encode(),
        f"{token}:{pwd_fp}:{exp}".encode(),
        hashlib.sha256,
    ).hexdigest()
    return hmac.compare_digest(sig, expected_sig)
        