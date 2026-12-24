from pydantic import BaseModel
from src.auth.schemas import Token


class DemoStatus(BaseModel):
    """Whether this deployment offers a demo, for the landing page.

    The client asks before rendering the button rather than discovering a 503
    after someone clicks it.
    """

    enabled: bool
    username: str | None = None
    notice: str | None = None


class DemoSession(Token):
    notice: str
