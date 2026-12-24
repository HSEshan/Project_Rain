"""What the shared demo account may not do.

Anyone can be the demo user without signing up, and every visitor is the same
account. So it can show everything, but it cannot reach a real person, and a real
person cannot reach it.
"""

from fastapi import Depends
from libs.demo import DEMO_EMAIL, DEMO_EMAIL_DOMAIN
from src.auth.utils import user_dependency
from src.utils.exceptions import ForbiddenException


async def _not_for_the_demo(user: user_dependency) -> None:
    if user.is_demo:
        raise ForbiddenException(
            "The shared demo account cannot do this. Create an account to try it."
        )


# A route dependency, for the ways into and out of a guild
not_for_the_demo = Depends(_not_for_the_demo)


def refuse_demo_contact(from_email: str, to_email: str) -> None:
    """Between the demo user and anyone but the seeded cast, in either direction."""
    pair = (from_email, to_email)
    if DEMO_EMAIL in pair and not all(
        email.endswith(f"@{DEMO_EMAIL_DOMAIN}") for email in pair
    ):
        raise ForbiddenException(
            "The shared demo account and real accounts cannot contact each other"
        )
