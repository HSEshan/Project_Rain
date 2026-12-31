"""What every section of the smoke test uses: requests, checks, SQL fixtures, probes."""

import json
import pathlib
import subprocess
import types
import urllib.error
import urllib.parse
import urllib.request
import uuid

import stack

BASE = stack.API
E2E = pathlib.Path(__file__).parent
FAILURES: list[str] = []


def call(method, path, body=None, token=None, expect=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req) as resp:
            status, payload = resp.status, resp.read().decode()
    except urllib.error.HTTPError as e:
        status, payload = e.code, e.read().decode()
    except urllib.error.URLError as e:
        raise SystemExit(f"Cannot reach {BASE} ({e}). Is `docker compose up` running?") from e

    try:
        parsed = json.loads(payload) if payload else None
    except json.JSONDecodeError:
        parsed = payload

    if expect is not None and status != expect:
        FAILURES.append(f"{method} {path} -> {status} (expected {expect}): {parsed}")
    return status, parsed


def check(name, condition, detail=""):
    if condition:
        print(f"  PASS  {name}")
    else:
        print(f"  FAIL  {name} {detail}")
        FAILURES.append(f"{name} {detail}")


def register(tag):
    """Register a user and return their id + bearer token."""
    username = f"{tag}_{uuid.uuid4().hex[:8]}"
    creds = {
        "username": username,
        "email": f"{username}@example.com",
        "password": "Passw0rd!23",
    }
    status, created = call("POST", "/auth/register", creds, expect=201)
    if status != 201:
        raise SystemExit(f"register failed for {username}: {status} {created}")

    # /auth/login takes an OAuth2 password form, not JSON
    form = urllib.parse.urlencode(
        {"username": creds["email"], "password": creds["password"]}
    ).encode()
    req = urllib.request.Request(BASE + "/auth/login", data=form, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(req) as resp:
        token = json.loads(resp.read().decode())["access_token"]

    return {"id": created["id"], "username": username, "token": token}


def login_form(username, password):
    """POST /auth/login, which takes an OAuth2 password form rather than JSON."""
    form = urllib.parse.urlencode({"username": username, "password": password}).encode()
    req = urllib.request.Request(BASE + "/auth/login", data=form, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    try:
        with urllib.request.urlopen(req) as resp:
            return resp.status, json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode() or "null")


def psql(statement: str) -> bool:
    """Run SQL against the dev database, for row shapes REST cannot create.

    Returns False (and skips the caller's check) when the docker CLI is absent,
    the same way `run_probe` degrades.
    """
    try:
        result = subprocess.run(
            stack.exec_in("postgres", "psql", "-U", "superuser", "-d", "devdb", "-c", statement),
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        print("  SKIP  sql fixture (docker CLI not found)")
        return False

    if result.returncode != 0:
        FAILURES.append(f"psql failed: {result.stderr[-400:]}")
        return False
    return True


def insert_messages(channel_id: str, sender_id: str, rows: str) -> bool:
    """Insert messages the way the app does: numbered from the channel's
    counter, in the same statement, so a fixture never leaves a gap or a
    duplicate in `seq`. `rows` is a SELECT of `(id, content, created_at)`;
    the rows are numbered in `(created_at, id)` order, after every number the
    channel has already given out, and `change_seq` starts equal to `seq`."""
    return psql(
        f"""
        WITH new_rows AS ({rows}),
        numbered AS (
            SELECT *, row_number() OVER (ORDER BY created_at, id) AS n FROM new_rows
        ),
        counter AS (
            UPDATE channels SET last_seq = last_seq + (SELECT count(*) FROM new_rows)
            WHERE id = '{channel_id}' RETURNING last_seq
        )
        INSERT INTO messages
            (id, sender_id, channel_id, content, created_at, seq, change_seq)
        SELECT numbered.id, '{sender_id}', '{channel_id}', numbered.content,
               numbered.created_at,
               counter.last_seq - (SELECT count(*) FROM new_rows) + numbered.n,
               counter.last_seq - (SELECT count(*) FROM new_rows) + numbered.n
        FROM numbered, counter
        """
    )


def one_message(content: str, message_id: str = "") -> str:
    """`rows` for `insert_messages`: a single message stamped now."""
    id_sql = f"'{message_id}'::uuid" if message_id else "gen_random_uuid()"
    return f"SELECT {id_sql} AS id, '{content}'::text AS content, now() AS created_at"


def run_probe(script_name: str, ctx: dict, label: str, service: str = "ws_gateway"):
    """Websocket clients live in the gateway container: it has `websockets` and
    sits on the compose network."""
    probe = E2E / script_name
    try:
        result = subprocess.run(
            stack.exec_in(service, "python", "-", json.dumps(ctx)),
            input=stack.script(probe.read_text(encoding="utf-8")),
            encoding="utf-8",
            capture_output=True,
        )
    except FileNotFoundError:
        print(f"  SKIP  {label} (docker CLI not found)")
        return

    print(result.stdout.rstrip() or f"  FAIL  {label} produced no output")
    if result.returncode != 0:
        FAILURES.append(f"{label} failed: {result.stderr[-800:]}")


class World(types.SimpleNamespace):
    """What one section leaves for a later one: people, guilds and channels.

    Everything else is local to its section. Each attribute is set by the section
    that creates it, so a section that needs one has to run after it.
    """


def session_call(path, cookie=None, form=None, method="POST", origin=None):
    """A request that can carry and read cookies, which `call` cannot.

    Returns (status, parsed body, list of Set-Cookie header values).
    """
    data = urllib.parse.urlencode(form).encode() if form is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if origin:
        req.add_header("Origin", origin)
    if form is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    else:
        # urllib sends no body for POST without data unless asked
        req.add_header("Content-Length", "0")
    if cookie:
        req.add_header("Cookie", cookie)
    try:
        with urllib.request.urlopen(req) as resp:
            status, payload, headers = resp.status, resp.read().decode(), resp.headers
    except urllib.error.HTTPError as e:
        status, payload, headers = e.code, e.read().decode(), e.headers
    try:
        parsed = json.loads(payload) if payload else None
    except json.JSONDecodeError:
        parsed = payload
    return status, parsed, headers.get_all("Set-Cookie") or []


def join(person, guild_id, inviter):
    """Invite someone to a guild and accept it as them."""
    _, invite = call(
        "POST",
        f"/guilds/{guild_id}/invite",
        {"user_id": person["id"]},
        token=inviter["token"],
    )
    call(
        "POST",
        f"/guilds/{guild_id}/invites/{invite['invite_id']}/accept",
        token=person["token"],
    )


def set_role(actor, target, role, guild_id):
    return call(
        "PATCH",
        f"/guilds/{guild_id}/members/{target['id']}",
        {"role": role},
        token=actor["token"],
    )


def roster(guild_id, reader):
    """Each member's role, by user id."""
    _, rows = call("GET", f"/guilds/{guild_id}/members", token=reader["token"])
    return {row["user_id"]: row["role"] for row in rows or []}


def newest_page(reader, channel):
    """The newest 100 messages: every test message written here is among them."""
    _, body = call("GET", f"/channels/{channel}/messages?limit=100", token=reader["token"])
    return (body or {}).get("messages", [])
