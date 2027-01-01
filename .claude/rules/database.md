---
paths:
  - "backend/libs/libs/db/**"
  - "backend/rest_api/alembic/**"
  - "backend/rest_api/src/database/**"
  - "backend/rest_api/src/jobs/**"
  - "backend/rest_api/src/message/**"
  - "backend/**/repository.py"
---

# Database and models

Changing the schema? Follow `.claude/skills/migration/SKILL.md`.

- **One models package**, `libs/libs/db/models/`, used by every service. No models inside a service.
- **Alembic owns the schema, and only `rest_api` migrates**, when it starts. `ws_gateway` waits for it to be healthy.
- Channel types: compare against the sets in `libs.db` (`DIRECT_CHANNEL_TYPES`, `CALLABLE_CHANNEL_TYPES`), not one member.
- A dependency that two services share goes in `libs/setup.py`, not in a `requirements.txt`.

## Sequence numbers

Every message and every change to one takes the next number of its channel (`channels.last_seq`). That is how a client knows it missed something.

- **`libs.db.allocate_seqs` is the only way to get a number, in the same transaction and savepoint as the insert.** A failed row then rolls the
  counter back with it. Any other way leaves gaps, which every client reads as lost messages.
- A new message takes one number: `seq`, with `change_seq` equal to it. Every edit and delete takes the next into `change_seq`. So `seq` alone
  has holes where edits were; both together do not.
- Numbers are never reused. The demo reset carries on from the last one.
- **Lock order: server, then channels by id, then messages.** The gateway takes no servers. `test_lock_order_postgres.py` forces the known
  conflicts; with `RAIN_STRESS=1` it also runs everything at once for 20 seconds. Joining inserts memberships in channel order for the same reason.
- `channel_members.last_read_seq` is a number too. See `.claude/rules/messages.md`.

## Deleted things

- **A deleted message is a tombstone:** text cleared, images deleted, `deleted_at` set, row kept, so a client that was away can be told.
  **Every read of visible messages filters `deleted_at IS NULL`.** Servers and channels are soft-deleted as well (`.claude/rules/people-guilds.md`).
- After 7 days `src/message/purge.py` removes the row and raises `channels.purged_seq` in the same transaction. A client asking from before
  that number is told to reload. `/changes` reads `purged_seq` **after** the rows, or it could miss a purge in between.
- Jobs run hourly in `worker` (`src/jobs/runner.py`) and claim rows with `SKIP LOCKED`, so several copies need no coordination.

## The database holds the "only one" rules

One membership per person and channel, one friend request per pair in either direction, lowercase emails, usernames unique whatever their case. An
insert that can race catches `IntegrityError`. The races are tested against Postgres in `tests/test_*_postgres.py`; SQLite cannot show them.
