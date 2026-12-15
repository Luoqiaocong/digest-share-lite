import secrets

import anyio
from argon2 import PasswordHasher
from argon2.exceptions import Argon2Error, InvalidHashError



_ph = PasswordHasher()

def generate_share_token()->str:
    return secrets.token_urlsafe(32)

async def hash_password(password: str) -> str:
    return await anyio.to_thread.run_sync(_ph.hash, password)


async def verify_password(password: str, hashed_password: str) -> bool:
    try:
        return await anyio.to_thread.run_sync(_ph.verify, hashed_password, password)
    except (Argon2Error, InvalidHashError):
        return False
