import structlog
from fastapi import WebSocketException, status
import jwt
from jwt import PyJWTError
from src.auth.models import CurrentUser
from src.core.config import settings

SECRET_KEY = settings.SECRET_KEY
ALGORITHM = settings.ALGORITHM

logger = structlog.get_logger()


async def get_current_user_ws(token: str) -> CurrentUser:
    try:
        payload = jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
        email = payload.get("sub")
        name = payload.get("name")
        id = payload.get("id")
        exp = payload.get("exp")
        if not email or not id:
            raise WebSocketException(
                code=status.WS_1008_POLICY_VIOLATION, reason="Invalid token payload"
            )
        return CurrentUser(id=str(id), name=name, email=email, exp=exp)
    except PyJWTError as e:
        logger.error(f"Error verifying user: {e}")
        raise WebSocketException(
            code=status.WS_1008_POLICY_VIOLATION, reason="Could not verify token"
        )
