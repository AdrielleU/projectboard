"""The second login step: a code from an authenticator app (TOTP, RFC 6238), or a recovery code.

Everyone needs it. Someone who has none yet gets a short login that can do nothing but set it up.
"""

import hmac
import secrets
import time

import pyotp
import segno
from cryptography.fernet import Fernet
from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.models import RecoveryCode, User
from app.security import token_hash

STEP = 30  # seconds one code lasts
RECOVERY_CODES = 8


def _box() -> Fernet:
    return Fernet(get_settings().secret_key.get_secret_value())


def new_secret() -> str:
    """Encrypted, ready to store: a copy of the database alone must not be enough to make codes."""
    return _box().encrypt(pyotp.random_base32().encode()).decode()


def plain(stored: str) -> str:
    return _box().decrypt(stored).decode()


def qr_code(stored: str, username: str) -> str:
    """As an image address (data:), so the secret is in no link and no log."""
    uri = pyotp.TOTP(plain(stored)).provisioning_uri(username, issuer_name="Project board")
    # Always black on white: phones can't read it the other way round.
    return segno.make(uri, error="m").svg_data_uri(scale=5, border=4, dark="#000", light="#fff")


def matching_step(stored: str, code: str, after: int | None) -> int | None:
    """The time step this code belongs to. One step either way, for clocks that are a little off;
    never one that was used before, so a code someone saw over your shoulder is worth nothing."""
    totp = pyotp.TOTP(plain(stored))
    current = int(time.time()) // STEP
    for step in (current, current - 1, current + 1):
        right = hmac.compare_digest(totp.at(step * STEP).encode(), code.encode())
        if right and (after is None or step > after):
            return step
    return None


def tidy(code: str) -> str:
    return "".join(c for c in code.lower() if c.isalnum())


async def check(db: AsyncSession, user: User, code: str) -> bool:
    """Use up a code. `user` must be locked, or two requests at once could both use the same one."""
    code = tidy(code)
    if user.totp_secret is None:
        return False
    if len(code) == 6:
        step = matching_step(user.totp_secret, code, user.totp_step)
        if step is not None:
            user.totp_step = step
        return step is not None
    used = await db.scalar(
        delete(RecoveryCode)
        .where(RecoveryCode.user_id == user.id, RecoveryCode.code_hash == token_hash(code))
        .returning(RecoveryCode.id)
    )
    return used is not None


async def new_recovery_codes(db: AsyncSession, user: User) -> list[str]:
    await db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
    raw = [secrets.token_hex(8) for _ in range(RECOVERY_CODES)]
    db.add_all(RecoveryCode(user_id=user.id, code_hash=token_hash(code)) for code in raw)
    return ["-".join(code[i : i + 4] for i in range(0, 16, 4)) for code in raw]


async def forget(db: AsyncSession, user: User) -> None:
    user.totp_secret = user.totp_step = None
    await db.execute(delete(RecoveryCode).where(RecoveryCode.user_id == user.id))
