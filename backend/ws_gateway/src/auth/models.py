from pydantic import BaseModel


class CurrentUser(BaseModel):
    email: str
    name: str
    id: str
    exp: int
    # None for a token from before tokens named their session
    session_id: str | None = None
