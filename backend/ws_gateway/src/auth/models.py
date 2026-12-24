from pydantic import BaseModel


class CurrentUser(BaseModel):
    email: str
    name: str
    id: str
    exp: int
    session_id: str
    is_demo: bool = False

    @property
    def limit_key(self) -> str:
        """Who a limit counts. The demo account is shared, so there it is the
        session: one visitor must not use up the next one's."""
        return self.session_id if self.is_demo else self.id
