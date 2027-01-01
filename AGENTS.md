# Rain: guide for coding agents

Rain is a chat app with servers, direct messages, voice, video and screen sharing, live at `voice.eshanhs.dev`. Real people
use it, and people also read the code to judge it: prefer clear, maintainable code over cleverness. Change existing code
when it is wrong, duplicated or in the way.

React 19, Vite and Zustand in front. Behind it `rest_api` and `ws_gateway` (FastAPI), and `worker` (rest_api's code: event
relay and jobs), sharing `backend/libs`. Postgres, Redis, LiveKit, Caddy, Docker Compose.

## Start here

Open the rules for the area you are changing. **Claude Code loads them by itself when it opens a matching file; other agents
must open them before editing.**

| Working on | Read |
|---|---|
| How the whole system fits together | `docs/architecture.md` |
| Any backend code | `.claude/rules/backend.md` |
| Any frontend code | `.claude/rules/frontend.md` |
| Models, sequence numbers, tombstones | `.claude/rules/database.md` |
| Changing the schema | `.claude/skills/migration/SKILL.md` |
| Events, websocket, Redis | `.claude/rules/events.md` |
| Messages, unread, read state | `.claude/rules/messages.md` |
| Sign-in, sessions, rate limits | `.claude/rules/auth.md` |
| Friends, DMs, groups, servers, permissions | `.claude/rules/people-guilds.md` |
| Uploads, avatars, attachments | `.claude/rules/media.md` |
| Demo account, tour, landing page, blog | `.claude/rules/demo-landing.md` |
| Calls, camera, screen share | `.claude/rules/voice.md` |
| Testing a call | `.claude/skills/voice-testing/SKILL.md` |
| Compose, Caddy, Dockerfiles, env files | `.claude/rules/infra.md` |
| Kubernetes | `.claude/rules/k8s.md`, then `k8s/README.md` |
| Tests and CI | `.claude/rules/testing.md` |
| Deploying | `.claude/skills/deploy/SKILL.md` |

Some notes exist only on the maintainer's machine: `STATUS.md` (what is deployed, the current focus; read it first when it is
there), `docs/plans/`, `docs/deploy/`. Without them, ask.

## Commands

```bash
python generate_env_files.py            # once; writes gitignored *.dev.env
cp Caddyfile.dev.example Caddyfile      # once
docker compose up --build               # http://localhost:8080
python backend/tests/e2e/smoke.py       # end to end, needs the stack running
docker compose run --rm --no-deps rest_api sh -c "pip install -q aiosqlite; python -m pytest tests -q"
docker compose run --rm --no-deps -w /app ws_gateway python -m unittest discover -s tests
python -m unittest discover -s backend/tests/unit
ruff check . && ruff format .
cd frontend && npx tsc -b && npx eslint src && npx vitest run
```

From Git Bash, prefix docker commands that use `-w` or `-v` with `MSYS_NO_PATHCONV=1`.

## Hard rules

- **Do not commit, push, amend or deploy unless asked.** Never force-push.
- **Production holds real accounts and messages.** Nothing destructive to data or schema without the owner's go-ahead.
- **Never read, print or copy secrets**: production env files, keys, database dumps.
- **Every route returning a database object declares a `response_model`.** It is the list of what may leave the server.
- **Audio and video never go through `ws_gateway` or Redis**, and no peer-to-peer WebRTC between browsers. Calls go through
  LiveKit; that question is closed.
- **A test must never make sound** through the owner's speakers.

## Working style

- Read the current code before editing. These guides can lag.
- Small, reviewable changes. Fix the bug or finish the feature; no refactors of unrelated modules on the way.
- Leave what you touch cleaner: delete dead code once nothing uses it (check the code, CI and compose), and say what went.
- User-facing copy is plain and factual, with no em dashes.

## Workflow

**Small fix:** reproduce it with a failing test, fix it, run the checks for the area.

**Anything spanning several files:**
1. Agree what "done" means with the owner. Write a plan: goal, what is out of scope, steps, how each step is verified.
2. Build one step at a time. Each step leaves production working.
3. Run the checks and show the real output.
4. Save the diff to a file and have the `reviewer` agent compare it with the plan. Fix what affects correctness.

**Done means:** tests pass, a regression test was seen failing without the fix, and anything you could not verify is said plainly.

## Keeping the guides true

| What changed | Where it goes |
|---|---|
| A trap that bit us, or a rule for one area | A test or lint rule if one can catch it, otherwise that area's file in `.claude/rules/` |
| How the system works | `docs/architecture.md` |
| Progress on planned work | The plan |
| What happened and when | The commit message |

This file stays under 150 lines: pointers here, detail there. Delete what is no longer true. `test_agent_docs.py` fails when
a guide names a file that does not exist.
