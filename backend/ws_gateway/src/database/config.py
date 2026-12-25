from libs.db import create_engine, create_session_factory
from src.core.config import settings

# Engine settings and the ORM models both live in `libs.db`; this service and
# rest_api must not drift apart on either. ws_gateway does not own the schema —
# rest_api runs the Alembic migrations.
#
# Kept open: the reads for `MAX_CONNECTING` people getting in at once, the batch
# writer and the recheck. Connections past `pool_size` are closed after one use,
# and opening each costs as much CPU as letting two people in.
engine = create_engine(settings.ASYNC_DB_URL, pool_size=6, max_overflow=11)
AsyncSessionLocal = create_session_factory(engine)
