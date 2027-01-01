---
paths:
  - "backend/**/*.py"
---

# Backend conventions

## Shape

- Routes call services, services call repositories. **The service owns the transaction** (`async with self.db.begin()`); a repository never
  commits, or it ends the transaction its caller is still holding.
- New endpoints: include the router in `rest_api/src/api/routes.py`, with `user_dependency` unless there is a documented reason.
- **Every route that returns a database object declares a `response_model`.** It is the list of what may leave the server, not
  documentation: without one, every column goes out. `smoke.py` checks the routes that return people.
- **Events are saved, not published:** `await outbox.add(self.db, ...)` inside the transaction of the change, after the locks that order it.
  The relay in `worker` sends them. Only `session_revoked` is published directly. LiveKit removals and file deletes wait for the commit.
- Messages are written over the websocket only.
- A new event type: `schema.py`, a dispatcher, then the frontend's generated types (`.claude/rules/frontend.md`).
- 404 means "you are not a member", because existence itself is private. 403 means "a member, but not allowed".
- **The demo account is part of the product.** Anything new that a visitor can create or join must be undone in `reset_demo_state`
  (`src/demo/seed.py`).
- Logging is structlog (`libs.logging`). No `print()`.

## Async traps, each of which has bitten

- **Never `asyncio.create_task` and walk away.** Its exceptions vanish. Await it, or use `asyncio.TaskGroup`. Three silent message losses
  came from this.
- **Never change shared state across an `await`.** Swap the object out first.
- **An error handler raises or returns.** Logging and carrying on is how a rolled-back message got published.
- `AsyncSession.delete()` is a coroutine. Without `await` it does nothing and reports success.
- A query before `db.begin()` starts a transaction by itself, and `begin()` then raises. Put permission checks inside the block.

## Others

- A validator's message is shown to people: one readable sentence naming every failing requirement, never a list object.
- `event` is structlog's own argument. `logger.debug("...", event=x)` raises, usually in an error path nobody has run.
- **No f-strings in a hot `logger.debug`**: the text is built even when debug is off. Pass fields.
- **What the gateway spends per delivery is the capacity of the server** (`backend/tests/load/README.md`). Measure with `cpusnap.sh` before adding
  work to `send_events_to_clients`.
