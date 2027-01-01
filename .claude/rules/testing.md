---
paths:
  - "backend/**/tests/**"
  - "frontend/**/*.test.ts"
  - "frontend/**/*.test.tsx"
  - ".github/workflows/**"
---

# Tests and CI

**A regression test counts only after it failed on the broken code.** One end-to-end test here once passed against the bug it was written for,
because it could not create the conditions. That case moved to a unit test, where the timing is controlled.

**Breaking code on purpose:** the dev containers mount `src/`, so an edit inside a container changes the working tree. Break a copy, or restore
it and read `git diff` before committing.

## Which test for what

| Suite | Covers | Needs |
|---|---|---|
| `backend/rest_api/tests/` | Services on SQLite in memory. `test_*_postgres.py`: races, in CI's end-to-end job | `aiosqlite`, or they **skip silently** |
| `backend/ws_gateway/tests/` | Ingest, batches, topics, reload and kick races | The env file, no database or Redis |
| `backend/libs/tests/` | Event bus, addressing, rate limits, sessions | `libs` installed |
| `backend/tests/unit/` | Scripts in the root, and that these guides name real files | Nothing |
| `frontend/` (`npx vitest run`) | Stores, socket, views | jsdom |
| `backend/tests/e2e/smoke.py` | The whole product over HTTP and websockets | The running stack |
| `backend/tests/load/ws_load.py --check` | 100 people, no delivery lost or doubled | The running stack |

- `smoke.py` holds the order; the checks are in `sections/`, one file per area. Its probes run inside the containers and write to the
  dev database.
- **A new event, or a change to what REST sends, extends `realtime_probe.py`.** It is the only test of the whole chain from REST to the socket.
- `worker_loss_probe.py` and `bus_loss_probe.py` kill a part mid-traffic and check that nothing is lost or out of order.
- `voice_probe.py` has LiveKit itself judge our join token. Sound between two browsers is what it cannot cover.
- `tests/conftest.py` does not enter the `TestClient` context on purpose: that would run the startup and need Postgres.
- `worker` will not start in dev? Its image is old: rebuild it with `rest_api`.

## CI (`.github/workflows/ci.yml`)

Three jobs side by side: backend tests with config and API contract checks; frontend lint, types, tests and build; the full stack end to end with
`alembic check` and the small load test. When all pass on `main`, a fourth builds and stores the production images. Env files are
generated in CI, so `generate_env_files.py` is tested as well. Deploying is a separate step that a person starts.

The load test limits the median latency, not p95, because one pause of a shared machine moves p95.
