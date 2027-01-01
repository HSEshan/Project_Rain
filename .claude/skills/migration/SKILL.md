---
name: migration
description: Change Rain's database schema with Alembic. Use when adding or changing a model, column, enum, index or constraint.
---

# Schema migration

1. Edit the model in `backend/libs/libs/db/models/`, and import a new model in its `__init__.py`, or Alembic does not see it.
2. **Rebuild the image** (`docker compose build rest_api worker ws_gateway`). `libs` is installed into it, not mounted: without this,
   autogenerate compares the database with the old models and writes an empty migration.
3. Generate: `docker compose exec rest_api alembic revision --autogenerate -m "what changed"`.
4. Read the file. Add by hand what autogenerate misses.
5. Run `alembic check`, then a downgrade and an upgrade, then `python backend/tests/e2e/smoke.py`.
6. Anything that drops, renames or rewrites production data needs the owner's go-ahead.

## What autogenerate misses

**Enum labels.** Adding a value to a Python enum produces a migration without it, and the first insert fails at runtime. Write
`ALTER TYPE ... ADD VALUE` by hand (revision `fea84dd353b1` is an example). SQLAlchemy stores enum **names**, so the label is
`GROUP_DM`, not `group_dm`. Postgres cannot remove a label, so the downgrade cannot undo it.

## On a database with people in it

- **Two releases for a breaking change:** add the new column and write both, then stop using the old one and drop it later.
- **Correcting old data must do nothing on a fresh database**, since both run the same history.
- **Locks:** a migration that locks `channels` and `channel_members` can deadlock with the running gateway. Stop `ws_gateway`, start
  the new `rest_api`, then the new gateway.
- `Base.metadata` has a naming convention for constraints. Leave it, or every constraint is renamed.
