"""What the shared demo account may not do.

Anyone can be the demo user without signing up, and every visitor is the same
account. So it can show everything, but it cannot reach a real person, and a real
person cannot reach it.
"""

from fastapi import Depends
from src.auth.utils import user_dependency
from src.demo.data import DEMO, DEMO_USERNAME
from src.utils.exceptions import ForbiddenException

_CAST = {DEMO_USERNAME, *(companion.username for companion in DEMO.companions)}
if DEMO.pending_requester:
    _CAST.add(DEMO.pending_requester.username)


async def _not_for_the_demo(user: user_dependency) -> None:
    if user.is_demo:
        raise ForbiddenException(
            "The shared demo account cannot do this. Create an account to try it."
        )


# A route dependency, for the ways into and out of a guild
not_for_the_demo = Depends(_not_for_the_demo)


def refuse_demo_contact(from_username: str, to_username: str) -> None:
    """The demo user may only befriend the seeded cast, and only they it."""
    if from_username == to_username or DEMO_USERNAME not in (from_username, to_username):
        return
    if not {from_username, to_username} <= _CAST:
        raise ForbiddenException(
            "The shared demo account cannot be friends with real accounts"
        )
