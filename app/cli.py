"""Manage people and orgs.

python -m app.cli add-user NAME [--admin]            asks for a password
python -m app.cli set-password NAME                  also signs the person out everywhere
python -m app.cli set-member ORG NAME ROLE           read, write, admin, or none to remove;
                                                     makes the org if it does not exist
python -m app.cli reset-mfa NAME                     lost phone and no recovery codes: signs the person
                                                     out, and the next sign-in sets it up again
python -m app.cli secret-key                         prints a new SECRET_KEY for .env
python -m app.cli push-key                           prints a new VAPID_PRIVATE_KEY for .env;
                                                     a new key means every browser must sign up again
"""

import argparse
import asyncio
import base64
import getpass
import re
import sys

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import delete, select

from app import mfa
from app.db import engine, sessionmaker
from app.models import Login, Org, OrgMember, Role, User
from app.security import MIN_PASSWORD, hash_password


async def add_user(username: str, name: str, password: str, *, admin: bool) -> str:
    if not re.fullmatch(r"[a-z0-9][a-z0-9._-]{0,49}", username):
        return "The username may have a-z, 0-9, dot, dash and underscore, up to 50 characters"
    if len(password) < MIN_PASSWORD:
        return f"The password needs at least {MIN_PASSWORD} characters"
    async with sessionmaker()() as db:
        if await db.scalar(select(User).where(User.username == username)):
            return f"{username} already exists"
        db.add(User(username=username, name=name, password_hash=hash_password(password), is_admin=admin))
        await db.commit()
    return ""


async def set_password(username: str, password: str) -> str:
    if len(password) < MIN_PASSWORD:
        return f"The password needs at least {MIN_PASSWORD} characters"
    async with sessionmaker()() as db:
        user = await db.scalar(select(User).where(User.username == username))
        if user is None:
            return f"No user named {username}"
        user.password_hash = hash_password(password)
        await db.execute(delete(Login).where(Login.user_id == user.id))
        await db.commit()
    return ""


async def reset_mfa(username: str) -> str:
    async with sessionmaker()() as db:
        user = await db.scalar(select(User).where(User.username == username))
        if user is None:
            return f"No user named {username}"
        await mfa.forget(db, user)
        await db.execute(delete(Login).where(Login.user_id == user.id))
        await db.commit()
    return ""


async def set_member(org_name: str, username: str, role: str) -> str:
    async with sessionmaker()() as db:
        user = await db.scalar(select(User).where(User.username == username))
        if user is None:
            return f"No user named {username}"
        org = await db.scalar(select(Org).where(Org.name == org_name))
        if org is None:
            if role == "none":
                return f"No org named {org_name}"
            org = Org(name=org_name)
            db.add(org)
            await db.flush()
        if role == "none":
            await db.execute(
                delete(OrgMember).where(OrgMember.org_id == org.id, OrgMember.user_id == user.id)
            )
        else:
            await db.merge(OrgMember(org_id=org.id, user_id=user.id, role=role))
        await db.commit()
    return ""


def push_key() -> str:
    number = ec.generate_private_key(ec.SECP256R1()).private_numbers().private_value
    return base64.urlsafe_b64encode(number.to_bytes(32)).rstrip(b"=").decode()


async def run(args: argparse.Namespace, password: str) -> str:
    try:
        if args.command == "set-member":
            return await set_member(args.org, args.username, args.role)
        if args.command == "reset-mfa":
            return await reset_mfa(args.username)
        if args.command == "add-user":
            return await add_user(args.username, args.name or args.username, password, admin=args.admin)
        return await set_password(args.username, password)
    finally:
        await engine().dispose()


def main() -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.cli", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    add = commands.add_parser("add-user")
    add.add_argument("username")
    add.add_argument("--name", help="the name shown on the board")
    add.add_argument("--admin", action="store_true", help="controls the lamp; their sessions light it")
    commands.add_parser("set-password").add_argument("username")
    member = commands.add_parser("set-member")
    member.add_argument("org")
    member.add_argument("username")
    member.add_argument("role", choices=[*Role, "none"])
    commands.add_parser("reset-mfa").add_argument("username")
    commands.add_parser("secret-key")
    commands.add_parser("push-key")
    args = parser.parse_args()
    if args.command == "push-key":
        print(push_key())
        return 0
    if args.command == "secret-key":
        print(Fernet.generate_key().decode())
        return 0

    needs_password = args.command in ("add-user", "set-password")
    password = getpass.getpass("Password: ") if needs_password else ""
    if needs_password and password != getpass.getpass("Again: "):
        print("The two passwords differ. Nothing was changed.", file=sys.stderr)
        return 1
    problem = asyncio.run(run(args, password))
    print(problem or f"{args.username}: done", file=sys.stderr if problem else sys.stdout)
    return 1 if problem else 0


if __name__ == "__main__":
    sys.exit(main())
