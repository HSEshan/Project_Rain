---
name: deploy
description: Deploy Rain to production. Use only when the owner has explicitly asked for a deploy in this conversation.
---

# Deploy Rain

Production has real accounts and messages. The server's address and the release script are in `docs/deploy/`, on the maintainer's
machine only. Without them, stop and ask.

1. **Confirm the owner asked for this deploy.** These need their own yes: a migration that drops, renames or rewrites data, a change to
   sign-in or sessions, and a change to env files, secrets or infrastructure.
2. **CI is green on that commit**, all four jobs, and the commit is on `origin/main`. The last job stores the images.
3. **Run the release script's check first.** It only reads: the expected commit is running, the schema matches, the images exist.
4. **Run the release.** It backs up the database, downloads the images and replaces one service at a time. The order is `rest_api`
   (it migrates on start), `worker` (the same code: always together, or nothing arrives live), `ws_gateway`, `frontend`.
   Never `frontend` before `ws_gateway` when both change.
5. **Verify:** containers healthy, logs clean, `/api/health` answers 200, row counts unchanged, and the change itself works on the live site.
6. **If something is wrong**, go back to the previous images, `frontend` first, then tell the owner. After a migration, run `alembic downgrade`
   in the new image first: an older `rest_api` does not know the new revision and will not start.
7. **Record it** in `STATUS.md`: commit, date, services, schema revision, backup file.

The server is small and shared with another project. Never `down -v`, never a global prune, never touch the other project's
containers, never read or print env files, keys or dumps.
