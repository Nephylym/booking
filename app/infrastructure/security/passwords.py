import asyncio

from pwdlib import PasswordHash


class Argon2PasswordHasher:
    """Argon2 hashing, run in a thread so it does not block the event loop."""

    def __init__(self) -> None:
        self._hasher = PasswordHash.recommended()

    async def hash(self, password: str) -> str:
        return await asyncio.to_thread(self._hasher.hash, password)

    async def verify(self, password: str, hashed_password: str) -> bool:
        return await asyncio.to_thread(self._hasher.verify, password, hashed_password)
