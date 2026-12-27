import os

# Before any app import: settings are read from the environment, and a local .env must not leak in.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL", "")
os.environ["SECRET_KEY"] = "dGVzdHMtb25seS1rZXktZG8tbm90LXVzZS1pdC0hISE="  # gitleaks:allow
os.environ["TIMEZONE"] = "America/Phoenix"  # not UTC, so a mix-up between the two shows
os.environ["COOKIE_SECURE"] = "false"
os.environ["LAMP_IP"] = ""
os.environ["STATUS_PAGE"] = "false"

import asyncio
import json
import socket
import subprocess
import sys
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from ipaddress import IPv4Address
from zoneinfo import ZoneInfo

import pyotp
import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text

from app.cli import add_user
from app.db import engine, sessionmaker
from app.lamp import Lamp
from app.main import app
from app.security import login_failures

UTC_ZONE = ZoneInfo("UTC")
PASSWORD = "correct horse battery"

NewClient = Callable[[], AsyncClient]
SignIn = Callable[..., Awaitable[AsyncClient]]


class FakeLamp:
    """A UDP socket on 127.0.0.1 that keeps what a real lamp would receive."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.setblocking(False)
        self.port: int = self.sock.getsockname()[1]

    def colors(self) -> list[str]:
        """The colours received since the last call."""
        found: list[str] = []
        while True:
            try:
                message = json.loads(self.sock.recv(65535))["msg"]
            except BlockingIOError:
                return found
            if message["cmd"] == "colorwc":
                c = message["data"]["color"]
                found.append(f"{c['r']:02x}{c['g']:02x}{c['b']:02x}")


@pytest.fixture(scope="session", autouse=True)
def database() -> None:
    subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True)


@pytest.fixture
def fake_lamp() -> Iterator[FakeLamp]:
    lamp = FakeLamp()
    yield lamp
    lamp.sock.close()


@pytest.fixture(autouse=True)
async def clean(fake_lamp: FakeLamp) -> AsyncIterator[None]:
    async with engine().begin() as db:
        await db.execute(text("TRUNCATE users, lamp_switch, orgs, tasks RESTART IDENTITY CASCADE"))
    login_failures.__init__()  # type: ignore[misc]
    app.state.lamp = Lamp(IPv4Address("127.0.0.1"), sessionmaker(), 120, UTC_ZONE, port=fake_lamp.port)
    yield


@pytest.fixture
async def new_client() -> AsyncIterator[NewClient]:
    clients: list[AsyncClient] = []

    def make() -> AsyncClient:
        clients.append(AsyncClient(transport=ASGITransport(app), base_url="http://board"))
        return clients[-1]

    yield make
    await asyncio.gather(*(client.aclose() for client in clients))


@pytest.fixture
def sign_in(new_client: NewClient) -> SignIn:
    """Create a person and return a signed-in client."""

    async def go(username: str = "ada", *, admin: bool = True) -> AsyncClient:
        assert await add_user(username, username.title(), PASSWORD, admin=admin) == ""
        client = new_client()
        response = await client.post("/api/login", json={"username": username, "password": PASSWORD})
        assert response.json() == {"next": "setup"}
        key = (await client.post("/api/mfa/setup")).json()["key"]
        done = await client.post("/api/mfa/confirm", json={"code": pyotp.TOTP(key).now()})
        assert done.status_code == 200, done.text
        return client

    return go


async def report(owner: AsyncClient, state: str, session: str = "s1", project: str = "demo") -> None:
    """Report a session state with a fresh key of this person."""
    key = (await owner.post("/api/keys", json={"name": "laptop"})).json()["key"]
    response = await owner.post(
        "/api/session-events",
        json={"session_id": session, "state": state, "project": project, "host": "pc"},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert response.status_code == 204, response.text
