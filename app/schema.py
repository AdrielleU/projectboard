"""Pieces shared by the request and response models."""

from collections.abc import Callable
from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict


def one_line(value: str) -> str:
    """Text from outside, safe to show and to store (Postgres refuses NUL)."""
    return "".join(c if c.isprintable() else " " for c in value).strip()


def many_lines(value: str) -> str:
    return value.replace("\x00", "").replace("\r\n", "\n").strip()


def _text(clean: Callable[[str], str]) -> BeforeValidator:
    # Before the length checks, so that a title of only spaces counts as empty.
    return BeforeValidator(lambda value: clean(value) if isinstance(value, str) else value)


OneLine = Annotated[str, _text(one_line)]
ManyLines = Annotated[str, _text(many_lines)]


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)
