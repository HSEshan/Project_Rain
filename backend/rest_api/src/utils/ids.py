"""Id parameters: every id in this API is a UUID (`libs.db.generate_id`).

Typed as `str` that must look like a UUID, rather than as `uuid.UUID`, so the
services keep receiving the strings they compare and query with. What it buys:
a malformed id is a 422 at the edge. Before, it reached Postgres, whose UUID
columns raised `DataError`, and with no handler for that the client got a 500
(authz review 2026-12-09, L6).

Lowered, because Postgres matches a UUID in any case and nothing else does: a
LiveKit room, a Redis key and a comparison in Python all see another id.
"""

from typing import Annotated

from fastapi import Path, Query
from pydantic import AfterValidator, StringConstraints

UUID_PATTERN = (
    r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)

# Most ids a bulk endpoint takes at once. The client asks for a sidebar's worth.
MAX_BULK_IDS = 200

Id = Annotated[str, StringConstraints(pattern=UUID_PATTERN), AfterValidator(str.lower)]
PathId = Annotated[str, Path(pattern=UUID_PATTERN), AfterValidator(str.lower)]
QueryId = Annotated[str, Query(pattern=UUID_PATTERN), AfterValidator(str.lower)]
