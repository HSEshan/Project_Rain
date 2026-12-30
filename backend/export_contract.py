"""Export the API without running the application lifespan."""

import argparse
import json
import sys
from pathlib import Path

from libs.db import ChannelType, GuildMemberRole, GuildMemberStatus
from libs.event.schema import Event, EventAction, EventType, TargetType
from libs.permissions import GuildPermission
from pydantic import TypeAdapter

BACKEND = Path(__file__).resolve().parent
OUTPUT = BACKEND.parent / "contract/openapi.json"
sys.path.insert(0, str(BACKEND / "rest_api"))

from src.core.setup import create_app
from src.user.schemas import FriendState

PREFIX = "#/components/schemas/"


def reachable(node, schemas, seen):
    if isinstance(node, list):
        for item in node:
            reachable(item, schemas, seen)
    elif isinstance(node, dict):
        ref = node.get("$ref", "")
        if ref.startswith(PREFIX):
            name = ref.removeprefix(PREFIX)
            if name not in seen:
                seen.add(name)
                reachable(schemas[name], schemas, seen)
        for value in node.values():
            reachable(value, schemas, seen)


def export_contract() -> bytes:
    spec = create_app().openapi()
    schemas = spec["components"]["schemas"]

    def add(name, schema):
        if schemas.setdefault(name, schema) != schema:
            raise ValueError(f"Conflicting schemas for {name}")

    event = Event.model_json_schema(ref_template=PREFIX + "{model}", mode="serialization")
    for name, schema in event.pop("$defs").items():
        add(name, schema)
    add("Event", event)
    enums = (
        EventType,
        EventAction,
        TargetType,
        ChannelType,
        GuildPermission,
        GuildMemberRole,
        GuildMemberStatus,
        FriendState,
    )
    for enum in enums:
        add(enum.__name__, TypeAdapter(enum).json_schema())
        schema = schemas[enum.__name__]
        schema["x-enum-varnames"] = [enum(value).name for value in schema["enum"]]

    # mark_read sets only the read position and unread count, without loading messages.
    marked = schemas["ReadState"].copy()
    marked["title"] = "MarkReadResponse"
    marked.pop("description", None)
    marked["properties"] = {
        key: value
        for key, value in marked["properties"].items()
        if key not in {"last_message_seq", "last_message_at"}
    }
    add("MarkReadResponse", marked)
    post = spec["paths"]["/channels/{channel_id}/read"]["post"]
    post["responses"]["200"]["content"]["application/json"]["schema"] = {
        "$ref": PREFIX + "MarkReadResponse"
    }

    inputs = set()
    outputs = {"Event"}
    reachable(event, schemas, outputs)
    for path in spec["paths"].values():
        for operation in path.values():
            reachable(operation.get("requestBody"), schemas, inputs)
            reachable(operation["responses"], schemas, outputs)
    # FastAPI adds validation errors separately. The handler strips input and ctx.
    outputs.difference_update({"HTTPValidationError", "ValidationError"})
    for name in outputs - inputs:
        schema = schemas[name]
        if schema.get("properties"):
            schema["required"] = sorted(schema["properties"])
    return (json.dumps(spec, indent=2, sort_keys=True) + "\n").encode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    data = export_contract()
    if args.check:
        if not OUTPUT.is_file() or OUTPUT.read_bytes() != data:
            sys.exit("Stale contract. Run python backend/export_contract.py")
    else:
        OUTPUT.parent.mkdir(exist_ok=True)
        OUTPUT.write_bytes(data)


if __name__ == "__main__":
    main()
