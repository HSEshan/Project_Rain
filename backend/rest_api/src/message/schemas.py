from typing import Optional

from libs.db import MAX_MESSAGE_LENGTH
from libs.db.changes import MessageResponse
from pydantic import BaseModel, field_validator


class MessageEdit(BaseModel):
    content: str

    @field_validator("content")
    @classmethod
    def _clean(cls, value: str) -> str:
        # The socket's rules, see `build_client_event`: a NUL cannot be stored
        value = value.replace("\x00", "")
        if len(value) > MAX_MESSAGE_LENGTH:
            raise ValueError(
                f"Messages can be up to {MAX_MESSAGE_LENGTH} characters"
            )
        return value


class MessagePage(BaseModel):
    """One page of a channel's history, oldest first.

    `next_cursor` fetches the page before this one, and is null once this page
    reaches the start of the channel. It is opaque: pass it back as `before`.

    `head` is the channel's newest change number, read before the messages:
    every change up to it is reflected in them, so a client that loads the
    newest page can follow the channel from `head` on, live and through
    `GET /channels/{id}/changes`.
    """

    messages: list[MessageResponse]
    next_cursor: Optional[str] = None
    head: int
