import asyncio
import time
from datetime import UTC, datetime, timedelta

import pyotp
import pytest
from httpx import AsyncClient, Response
from sqlalchemy import text
from structlog.testing import capture_logs

from app import mfa
from app.cli import add_user, reset_mfa
from app.config import Settings
from app.db import engine
from tests.conftest import PASSWORD, NewClient, SignIn
from tests.test_notices import notice_key, sql


async def enter(client: AsyncClient, code: str = "", password: str = PASSWORD) -> Response:
    body = {"username": "ada", "password": password, "code": code}
    return await client.post("/api/login", json=body)


async def set_up(client: AsyncClient) -> tuple[pyotp.TOTP, list[str]]:
    assert (await enter(client)).json() == {"next": "setup"}
    totp = pyotp.TOTP((await client.post("/api/mfa/setup")).json()["key"])
    done = await client.post("/api/mfa/confirm", json={"code": totp.now()})
    return totp, done.json()["recovery_codes"]


@pytest.fixture
async def ada(new_client: NewClient) -> AsyncClient:
    assert await add_user("ada", "Ada", PASSWORD, admin=True) == ""
    return new_client()


def later(totp: pyotp.TOTP, steps: int = 1) -> str:
    """A code from the near future: the ones for now are used up."""
    return totp.at(int(time.time()) + steps * mfa.STEP)


async def test_the_password_alone_reaches_nothing(ada: AsyncClient) -> None:
    assert (await enter(ada)).json() == {"next": "setup"}
    assert (await ada.get("/api/me")).json()["mfa_ready"] is False
    for path in ("orgs", "sessions", "keys", "lamp", "notices", "notify", "mfa"):
        assert (await ada.get(f"/api/{path}")).status_code == 403, path
    assert (await ada.post("/api/keys", json={"name": "k"})).status_code == 403
    assert (await ada.post("/api/mfa/replace", json={"code": "123456"})).status_code == 403


async def test_first_sign_in(ada: AsyncClient, new_client: NewClient) -> None:
    other = new_client()
    assert (await enter(other)).json() == {"next": "setup"}  # someone else who knows the password
    await enter(ada)
    first, again = [(await ada.post("/api/mfa/setup")).json() for _ in range(2)]
    assert first == again and first["qr"].startswith("data:image/svg+xml")
    assert (await ada.post("/api/mfa/confirm", json={"code": "abc"})).status_code == 422
    code = pyotp.TOTP(first["key"]).now()
    done = await ada.post("/api/mfa/confirm", json={"code": f"{code[:3]} {code[3:]}"})
    assert len(set(done.json()["recovery_codes"])) == 8
    assert (await ada.get("/api/me")).json()["mfa_ready"] is True
    assert (await ada.get("/api/mfa")).json() == {"recovery_codes_left": 8}
    assert (await other.get("/api/me")).status_code == 401  # out, with no way to set up their own
    assert (await ada.post("/api/mfa/setup")).status_code == 409


async def test_signing_in_with_a_code(ada: AsyncClient, new_client: NewClient) -> None:
    totp, _ = await set_up(ada)
    # Not from the clock: a new code can start at any moment, also between two lines here.
    async with engine().begin() as db:
        step = await db.scalar(text("SELECT totp_step FROM users"))
    used, fresh = totp.at(step * mfa.STEP), totp.at((step + 1) * mfa.STEP)
    client = new_client()
    assert (await enter(client)).json() == {"next": "code"}
    assert "projectboard_login" not in client.cookies
    assert (await enter(client, used)).status_code == 401  # used during the set-up
    assert (await enter(client, fresh, password="wrong password")).status_code == 401
    assert (await enter(client, fresh)).json() == {"next": "board"}
    assert (await client.get("/api/me")).json()["mfa_ready"] is True
    assert (await enter(new_client(), fresh)).status_code == 401  # the same code again


async def test_one_code_works_for_one_of_two_at_once(ada: AsyncClient, new_client: NewClient) -> None:
    totp, _ = await set_up(ada)
    code = later(totp)
    answers = await asyncio.gather(*(enter(new_client(), code) for _ in range(4)))
    assert sorted(answer.status_code for answer in answers) == [200, 401, 401, 401]


async def test_guessing_codes_is_stopped(ada: AsyncClient, new_client: NewClient) -> None:
    totp, _ = await set_up(ada)
    client = new_client()
    answers = await asyncio.gather(*(enter(client, "abcdef") for _ in range(12)))
    codes = sorted(answer.status_code for answer in answers)
    assert codes == [401] * 5 + [429] * 7  # also when they all come at the same moment
    assert (await enter(client, later(totp))).status_code == 429


async def test_the_password_does_not_reset_the_count(ada: AsyncClient, new_client: NewClient) -> None:
    await set_up(ada)
    client = new_client()
    for _ in range(5):
        assert (await enter(client)).json() == {"next": "code"}
        assert (await enter(client, "abcdef")).status_code == 401
    assert (await enter(client)).status_code == 429


async def test_recovery_codes_work_once(ada: AsyncClient, new_client: NewClient) -> None:
    _, codes = await set_up(ada)
    client = new_client()
    assert (await enter(client, codes[0].upper())).json() == {"next": "board"}
    assert (await client.get("/api/mfa")).json() == {"recovery_codes_left": 7}
    assert (await enter(new_client(), codes[0])).status_code == 401


async def test_a_new_phone(ada: AsyncClient, new_client: NewClient) -> None:
    totp, codes = await set_up(ada)
    laptop = new_client()
    await enter(laptop, later(totp))
    assert (await ada.post("/api/mfa/replace", json={"code": "abcdef"})).status_code == 422
    assert (await ada.post("/api/mfa/replace", json={"code": codes[0]})).status_code == 204
    assert (await laptop.get("/api/me")).status_code == 401
    assert (await ada.get("/api/keys")).status_code == 403
    key = (await ada.post("/api/mfa/setup")).json()["key"]
    assert key != totp.secret
    fresh = await ada.post("/api/mfa/confirm", json={"code": pyotp.TOTP(key).now()})
    assert codes[1] not in fresh.json()["recovery_codes"]
    assert (await enter(new_client(), codes[1])).status_code == 401  # the old ones are gone


async def test_reset_from_the_command_line(ada: AsyncClient) -> None:
    await set_up(ada)
    assert "No user" in await reset_mfa("nobody")
    assert await reset_mfa("ada") == ""
    assert (await ada.get("/api/me")).status_code == 401
    assert (await enter(ada)).json() == {"next": "setup"}


async def test_the_database_holds_no_usable_secret(ada: AsyncClient) -> None:
    totp, codes = await set_up(ada)
    async with engine().begin() as db:
        stored = await db.scalar(text("SELECT totp_secret FROM users"))
        hashes = list(await db.scalars(text("SELECT code_hash FROM recovery_codes")))
    assert totp.secret not in stored and mfa.plain(stored) == totp.secret
    assert not {mfa.tidy(code) for code in codes} & set(hashes)


def test_a_bad_secret_key_stops_the_app() -> None:
    with pytest.raises(ValueError, match="secret-key"):
        Settings(database_url="x", secret_key="change-me")  # type: ignore[arg-type]


# ---- keys that end ----
async def test_refused_keys_are_logged(sign_in: SignIn) -> None:
    ada = await sign_in()
    headers = await notice_key(ada)
    body = {"ref": "r", "kind": "alert", "title": "t"}
    with capture_logs() as logs:
        await ada.post(
            "/api/session-events",
            json={"session_id": "s", "state": "idle", "project": "p", "host": "h"},
            headers=headers,
        )
        await sql("UPDATE agent_keys SET expires_at = now()")
        await ada.put("/api/notices", json=body, headers=headers)
        await ada.put("/api/notices", json=body, headers={"Authorization": "Bearer pb_guess"})
    refused = [entry for entry in logs if entry["event"] == "key_refused"]
    assert [entry["reason"] for entry in refused] == ["made for something else", "expired", "unknown"]
    assert "pb_" not in str(logs)


async def test_which_keys_are_ending(sign_in: SignIn) -> None:
    ada = await sign_in()

    async def ending() -> list[str]:
        return [key["name"] for key in (await ada.get("/api/keys")).json() if key["ending"]]

    await notice_key(ada, "billing")
    await notice_key(ada, "monitoring")
    assert await ending() == []
    soon = (datetime.now(UTC) + timedelta(days=6)).isoformat()
    await sql(f"UPDATE agent_keys SET expires_at = '{soon}' WHERE name = 'billing'")  # noqa: S608
    assert await ending() == ["billing"]
    await notice_key(ada, "billing")
    assert await ending() == []
