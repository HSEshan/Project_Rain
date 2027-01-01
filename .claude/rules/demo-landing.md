---
paths:
  - "backend/rest_api/src/demo/**"
  - "frontend/src/landing/**"
  - "frontend/src/tour/**"
  - "frontend/src/signedIn.ts"
  - "frontend/src/App.tsx"
  - "frontend/scripts/**"
  - "frontend/nginx/**"
  - "blog/**"
---

# Demo account, tour and landing page

- `POST /api/demo/login` takes no credentials and returns one server-chosen
  account; seeded accounts hold a discarded random password. **Every login
  resets the demo** (`reset_demo_state`), behind a 10s Redis cooldown. Anything
  new a user can create or join must be undone there; its shape lives in
  `src/demo/data.py`. `smoke.py` compares everything a visitor can see before and
  after a visit; add the new thing to `demo_contents`. The visitor owns the demo guild.
- The tour (`frontend/src/tour/`) targets `data-tour` attributes; every step
  needs a `route`.
- The signed-in app is lazy-loaded from one barrel, `src/signedIn.ts`; add new
  routes there, not to `App.tsx`. `livekit-client` is loaded on first join; import
  its types with `import type` only. The headline is not animated (it is the
  LCP). Product shots are real screenshots from
  `frontend/scripts/capture-screenshots.mjs`. Feature copy lists what ships today.
- nginx: `index.html` `no-cache`, `/assets/` immutable. `frontend/.env` is
  inlined at build time (`VITE_*`); `generate_env_files.py` leaves an existing one
  alone.
- **The landing page is for peers and recruiters too**: few words, none that only an engineer knows, no
  "self-hosted". Figures on it are measured. The demo's conversations follow the same rule.
- **Blog (`blog/`): machinery only.** Post content (posts, drafts, pictures, topics) never goes in this repo; `build.py`
  refuses a content folder inside it. Tests use dummy text.
