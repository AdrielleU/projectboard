import base64
import json
import smtplib
import threading
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import Any

import http_ece
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from httpx import AsyncClient
from sqlalchemy import text

from app import notify, notify_api
from app.cli import push_key, set_member
from app.config import Settings
from app.db import engine, sessionmaker
from app.main import app
from app.notify import Notifier, push_host_ok
from tests.conftest import SignIn, report
from tests.test_notices import notice_key, send, sql

MAIL = "board@example.com"
ALL = ["alert", "approval", "deadline", "session"]


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class Phone:
    """A push service on 127.0.0.1 and the browser behind it, which decrypts what arrives."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.secret = b"0123456789abcdef"
        self.answer = 201
        self.messages: list[dict[str, str]] = []
        self.headers: dict[str, str] = {}
        phone = self

        class Service(BaseHTTPRequestHandler):
            def do_POST(self) -> None:
                body = self.rfile.read(int(self.headers["Content-Length"]))
                if phone.answer == 201:
                    plain = http_ece.decrypt(
                        body, private_key=phone.key, auth_secret=phone.secret, version="aes128gcm"
                    )
                    phone.messages.append(json.loads(plain))
                    phone.headers = {name.lower(): value for name, value in self.headers.items()}
                self.send_response(phone.answer)
                self.end_headers()

            def log_message(self, *_: object) -> None:
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Service)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def subscription(self, name: str = "Phone") -> dict[str, str]:
        public = self.key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        return {
            "endpoint": f"http://127.0.0.1:{self.server.server_port}/{name}",
            "p256dh": b64(public),
            "auth": b64(self.secret),
            "name": name,
        }


class Mail:
    """Stands in for smtplib.SMTP."""

    sent: list[EmailMessage]
    error: Exception | None
    steps: list[str]

    def __init__(self, host: str, port: int, timeout: float) -> None:
        Mail.steps = [f"{host}:{port}"]

    def __enter__(self) -> Mail:
        return self

    def __exit__(self, *_: object) -> None:
        pass

    def starttls(self, *, context: Any) -> None:
        assert context.check_hostname
        Mail.steps.append("starttls")

    def login(self, user: str, password: str) -> None:
        Mail.steps.append(f"login {user}")
        if Mail.error:
            raise Mail.error

    def send_message(self, message: EmailMessage) -> None:
        Mail.sent.append(message)


@pytest.fixture
def phone(monkeypatch: pytest.MonkeyPatch) -> Iterator[Phone]:
    monkeypatch.setattr(notify, "push_host_ok", lambda _: True)
    phone = Phone()
    yield phone
    phone.server.shutdown()
    phone.server.server_close()


@pytest.fixture(autouse=True)
def notifier(monkeypatch: pytest.MonkeyPatch) -> Notifier:
    Mail.sent, Mail.error, Mail.steps = [], None, []
    monkeypatch.setattr(smtplib, "SMTP", Mail)
    notify_api.last_test.clear()
    settings = Settings(  # type: ignore[call-arg]
        database_url="x",
        public_url="https://board.example.com",
        smtp_user=MAIL,
        smtp_password="secret",  # type: ignore[arg-type]
        vapid_private_key=push_key(),  # type: ignore[arg-type]
    )
    app.state.notifier = Notifier(settings, sessionmaker())
    found: Notifier = app.state.notifier
    return found


async def tick(notifier: Notifier) -> None:
    await notifier.collect()
    await notifier.send_waiting()


async def choose(
    client: AsyncClient, email: list[str], push: list[str], to: str | None = "ada@example.com"
) -> None:
    body = {"email": to, "email_events": email, "push_events": push}
    assert (await client.put("/api/notify", json=body)).status_code == 204


async def left() -> int:
    async with engine().begin() as db:
        return int(await db.scalar(text("SELECT count(*) FROM deliveries")) or 0)


@pytest.fixture
def at(monkeypatch: pytest.MonkeyPatch) -> Any:
    def go(moment: datetime) -> None:
        monkeypatch.setattr(notify, "now", lambda: moment)

    return go


async def test_one_message_for_things_that_happen_together(
    sign_in: SignIn, notifier: Notifier, phone: Phone
) -> None:
    ada = await sign_in()
    await choose(ada, ["approval"], ALL)
    assert (await ada.post("/api/notify/devices", json=phone.subscription())).status_code == 204
    key = await notice_key(ada)
    for number in range(7):
        await send(ada, key, ref=str(number), title=f"Deploy {number}?")
    await send(ada, key, ref="quiet", urgent=False)
    await tick(notifier)
    await tick(notifier)

    [message] = phone.messages
    assert message["title"] == "7 approvals are waiting"
    assert message["body"].splitlines()[0] == "Deploy 0? (billing)"
    assert message["body"].splitlines()[-1] == "and 2 more"
    assert phone.headers["authorization"].startswith("vapid t=")
    [mail] = Mail.sent
    assert (mail["To"], mail["Subject"]) == ("ada@example.com", "7 approvals are waiting")
    assert "https://board.example.com/" in mail.get_content()
    assert Mail.steps == ["smtp.gmail.com:587", "starttls", f"login {MAIL}"]

    await send(ada, key, ref="1", open=False)
    await send(ada, key, ref="1", title="Deploy 1 again?")
    await tick(notifier)
    assert phone.messages[-1]["title"] == "An approval is waiting"
    assert await left() == 0


async def test_each_person_gets_what_they_chose(sign_in: SignIn, notifier: Notifier, phone: Phone) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    await choose(ada, [], ["alert"])
    await choose(bob, ["alert"], [], to="bob@example.com")
    await ada.post("/api/notify/devices", json=phone.subscription())
    await send(ada, await notice_key(ada), title="Ada only")
    await send(bob, await notice_key(bob), kind="alert", title="Bob only")
    await tick(notifier)
    assert phone.messages == []
    assert [(mail["To"], mail["Subject"]) for mail in Mail.sent] == [("bob@example.com", "Alert")]


async def test_a_session_has_to_wait_a_minute(sign_in: SignIn, notifier: Notifier, phone: Phone) -> None:
    ada = await sign_in()
    await choose(ada, [], ALL)
    await ada.post("/api/notify/devices", json=phone.subscription())
    await report(ada, "attention", project="shop")
    await tick(notifier)
    assert phone.messages == []
    await sql("UPDATE claude_sessions SET state_since = now() - interval '2 minutes'")
    await tick(notifier)
    await tick(notifier)
    assert [(m["title"], m["body"]) for m in phone.messages] == [("Claude needs you", "shop")]
    await report(ada, "working", project="shop")
    await report(ada, "attention", project="shop")
    await sql(
        "UPDATE claude_sessions SET told_at = now() - interval '9 minutes',"
        " state_since = now() - interval '2 minutes'"
    )
    await tick(notifier)
    assert len(phone.messages) == 2


async def test_a_key_that_ends(sign_in: SignIn, notifier: Notifier, at: Any) -> None:
    ada = await sign_in()
    await choose(ada, [], [])  # nobody can switch this one off
    await notice_key(ada, "monitoring")
    end = datetime(2027, 3, 1, 12, tzinfo=UTC)
    await sql(f"UPDATE agent_keys SET expires_at = '{end.isoformat()}'")  # noqa: S608
    for days, messages in ((-8, 0), (-7, 1), (-1, 1), (0, 2), (5, 2)):
        at(end + timedelta(days=days))
        await tick(notifier)
        assert len(Mail.sent) == messages, days
    assert Mail.sent[0]["Subject"] == "A key needs replacing"
    assert Mail.sent[0].get_content().startswith("monitoring: ends 01 Mar\nMake a new one")
    assert Mail.sent[1].get_content().startswith("monitoring: ended 01 Mar")


async def test_deadlines_once_in_the_morning(sign_in: SignIn, notifier: Notifier, at: Any) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    await choose(ada, ["deadline"], [])
    await choose(bob, ["deadline"], [], to="bob@example.com")
    assert await set_member("Acme", "ada", "admin") == ""
    org = (await ada.get("/api/orgs")).json()[0]["id"]
    project = (await ada.post(f"/api/orgs/{org}/projects", json={"name": "Web"})).json()["id"]
    for title, due in (("Pay\nrent", "2027-01-05"), ("Old thing", "2026-12-30"), ("Later", "2027-01-09")):
        task = (await ada.post(f"/api/projects/{project}/tasks", json={"title": title})).json()["id"]
        assert (await ada.patch(f"/api/tasks/{task}", json={"due_on": due})).status_code == 204

    def phoenix(day: int, hour: int) -> datetime:
        return datetime(2027, 1, day, hour, tzinfo=UTC) + timedelta(hours=7)

    at(phoenix(5, 7))
    await tick(notifier)
    assert Mail.sent == []
    at(phoenix(5, 8))
    await tick(notifier)
    at(phoenix(5, 12))
    await tick(notifier)
    [mail] = Mail.sent  # one, and nothing for bob, who is not in the org
    assert (mail["To"], mail["Subject"]) == ("ada@example.com", "2 tasks are due")
    assert mail.get_content().splitlines()[:2] == [
        "#1 Pay rent (today)",
        "#2 Old thing (late since 30 Dec)",
    ]
    at(phoenix(6, 8))  # only late ones left, on a Wednesday
    await tick(notifier)
    assert len(Mail.sent) == 1
    at(phoenix(11, 8))  # Monday
    await tick(notifier)
    assert Mail.sent[1]["Subject"] == "3 tasks are due"


async def test_a_mail_server_that_is_down(sign_in: SignIn, notifier: Notifier, at: Any) -> None:
    ada = await sign_in()
    await choose(ada, ["approval"], [])
    await send(ada, await notice_key(ada))
    start = datetime.now(UTC) + timedelta(seconds=5)
    Mail.error = OSError("secret-host.example unreachable")
    at(start)
    await tick(notifier)
    await tick(notifier)  # not due again yet
    assert await left() == 1
    Mail.error = None
    at(start + timedelta(minutes=2))
    await tick(notifier)
    assert (len(Mail.sent), await left()) == (1, 0)

    await send(ada, await notice_key(ada), ref="second")
    Mail.error = OSError()
    await tick(notifier)
    at(start + timedelta(days=2))  # by now it is no news
    Mail.error = None
    await tick(notifier)
    assert (len(Mail.sent), await left()) == (1, 0)


async def test_a_browser_that_is_gone(sign_in: SignIn, notifier: Notifier, phone: Phone) -> None:
    ada = await sign_in()
    await choose(ada, [], ALL, to=None)
    await ada.post("/api/notify/devices", json=phone.subscription())
    phone.answer = 500
    [result] = (await ada.post("/api/notify/test")).json()
    assert result == {"to": "Phone", "problem": "Sending failed (WebPushException)"}
    assert (await ada.post("/api/notify/test")).status_code == 429
    phone.answer = 410
    await send(ada, await notice_key(ada))
    await tick(notifier)
    assert (await ada.get("/api/notify")).json()["devices"] == []
    assert await left() == 0


async def test_test_message(sign_in: SignIn, phone: Phone) -> None:
    ada = await sign_in()
    await choose(ada, [], [])  # a test goes everywhere, whatever is chosen
    await ada.post("/api/notify/devices", json=phone.subscription())
    results = (await ada.post("/api/notify/test")).json()
    assert results == [{"to": "Email", "problem": ""}, {"to": "Phone", "problem": ""}]
    notify_api.last_test.clear()
    Mail.error = smtplib.SMTPAuthenticationError(535, b"no")
    assert (await ada.post("/api/notify/test")).json()[0]["problem"] == "The mail server refused the login"
    assert await left() == 0


async def test_browsers_belong_to_who_signed_up_last(sign_in: SignIn, phone: Phone) -> None:
    ada, bob = await sign_in(), await sign_in("bob", admin=False)
    await ada.post("/api/notify/devices", json=phone.subscription())
    [mine] = (await ada.get("/api/notify")).json()["devices"]
    assert (await bob.delete(f"/api/notify/devices/{mine['id']}")).status_code == 404
    await bob.post("/api/notify/devices", json=phone.subscription())
    assert (await ada.get("/api/notify")).json()["devices"] == []
    assert (await bob.delete(f"/api/notify/devices/{mine['id']}")).status_code == 204
    for number in range(10):
        await ada.post("/api/notify/devices", json=phone.subscription(f"p{number}"))
    assert (await ada.post("/api/notify/devices", json=phone.subscription("p10"))).status_code == 409


async def test_bad_settings_are_refused(sign_in: SignIn) -> None:
    ada = await sign_in()
    for email in ("nobody", "a@b", "a@b.c, d@e.f", "x <a@b.c>"):
        body: dict[str, Any] = {"email": email, "email_events": [], "push_events": []}
        assert (await ada.put("/api/notify", json=body)).status_code == 422, email
    inside = {"endpoint": "https://10.0.0.5/x", "p256dh": "a", "auth": "b", "name": "n"}
    assert (await ada.post("/api/notify/devices", json=inside)).status_code == 422


@pytest.mark.parametrize(
    ("endpoint", "ok"),
    [
        ("https://fcm.googleapis.com/fcm/send/abc", True),
        ("https://web.push.apple.com/abc", True),
        ("https://wns2-by3p.notify.windows.com/w/?token=x", True),
        ("http://fcm.googleapis.com/x", False),
        ("https://fcm.googleapis.com:22/x", False),
        ("https://fcm.googleapis.com@10.0.0.5/x", False),
        ("https://evilpush.apple.com.example/x", False),
        ("https://10.0.0.5/x", False),
        ("nonsense", False),
    ],
)
def test_only_real_push_services(endpoint: str, ok: bool) -> None:
    assert push_host_ok(endpoint) is ok


async def test_nothing_set_up(sign_in: SignIn) -> None:
    app.state.notifier = Notifier(Settings(database_url="x"), sessionmaker())  # type: ignore[call-arg]
    ada = await sign_in()
    await choose(ada, ALL, ALL)
    state = (await ada.get("/api/notify")).json()
    assert (state["email_ready"], state["push_key"]) == (False, None)
    await send(ada, await notice_key(ada))
    await tick(app.state.notifier)
    assert await left() == 0


@pytest.mark.parametrize(
    "bad",
    [
        {"smtp_user": MAIL, "public_url": "https://b.example"},
        {"smtp_user": MAIL, "smtp_password": "x"},
        {"public_url": "https://b.example/"},
        {"vapid_private_key": "nonsense", "public_url": "https://b.example"},
    ],
)
def test_half_a_setup_stops_the_app(bad: dict[str, str]) -> None:
    with pytest.raises(ValueError):
        Settings(database_url="x", **bad)  # type: ignore[arg-type]
