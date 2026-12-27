"""Settings from the environment, checked at startup: a missing or bad value stops the app."""

import base64
from functools import cached_property, lru_cache
from ipaddress import IPv4Address
from typing import Literal, Self
from zoneinfo import ZoneInfo

from cryptography.fernet import Fernet
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from py_vapid import Vapid02
from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    secret_key: SecretStr  # encrypts the authenticator secrets; `python -m app.cli secret-key`
    cookie_secure: bool = True
    login_hours: int = Field(default=12, ge=1, le=168)
    lamp_ip: IPv4Address | None = None
    status_page: bool = False  # lets orgs turn on /status/ADDRESS, without a login
    session_stale_minutes: int = Field(default=120, ge=1)
    timezone: ZoneInfo = ZoneInfo("UTC")  # decides when a deadline has passed
    public_url: str = Field(default="", pattern=r"^(https?://[^\s/]+)?$")  # for links in messages
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: SecretStr = SecretStr("")
    vapid_private_key: SecretStr = SecretStr("")  # signs push messages; `python -m app.cli push-key`
    log_level: Literal["debug", "info", "warning", "error"] = "info"

    @field_validator("lamp_ip", mode="before")
    @classmethod
    def empty_means_no_lamp(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("secret_key")
    @classmethod
    def a_real_key(cls, value: SecretStr) -> SecretStr:
        try:
            Fernet(value.get_secret_value())
        except ValueError:
            raise ValueError("Not a key. Make one with: python -m app.cli secret-key") from None
        return value

    @model_validator(mode="after")
    def messages_need_all_their_parts(self) -> Self:
        if bool(self.smtp_user) != bool(self.smtp_password.get_secret_value()):
            raise ValueError("SMTP_USER and SMTP_PASSWORD belong together: set both or neither")
        if (self.email_ready or self.push_ready) and not self.public_url:
            raise ValueError("Email and push need PUBLIC_URL, the address people open the board at")
        if self.push_ready:
            _ = self.vapid_public_key  # a bad key must stop the start, not the first message
        return self

    @property
    def email_ready(self) -> bool:
        return bool(self.smtp_user)

    @property
    def push_ready(self) -> bool:
        return bool(self.vapid_private_key.get_secret_value())

    @cached_property
    def vapid_public_key(self) -> str:
        key = Vapid02.from_string(self.vapid_private_key.get_secret_value()).public_key
        raw = key.public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
