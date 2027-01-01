---
paths:
  - "backend/rest_api/src/auth/**"
  - "backend/rest_api/src/core/rate_limit.py"
  - "backend/libs/libs/rate_limit.py"
  - "frontend/src/auth/**"
  - "frontend/src/shared/session*"
  - "frontend/src/shared/apiClientBase.ts"
  - "frontend/src/realtime/WebsocketProvider.tsx"
---

# Auth and sessions

- Access token: a JWT in an `httpOnly` cookie, 60 min, set by rest_api
  (`auth/cookies.py`; name in `libs.cookies`, `__Host-` in production). REST and the
  websocket both use it. **The page never holds a token**: it keeps `rain_user`
  (id, username, expiry), which proves nothing. A bearer header still works, for
  scripts and tests; mint those with a `session_id`, since a token without `sid` is refused.
- **A cookie only counts with an `Origin` in `CORS_ALLOWED_ORIGINS`** (`libs.origins`,
  same value in rest_api and ws_gateway, or every socket and every change is refused):
  for unsafe methods in `get_current_user`, for every websocket. Sign-in, refresh,
  sign-out and demo sign-in refuse other sites (`auth/origin.py`). So no route may
  change anything on a GET.
- Refresh token: 48 random bytes in an `httpOnly` cookie on `/api/auth`, stored
  as SHA-256, 30 days absolute (`expires_at` inherited on rotation). `rain_session`
  is a readable hint (`1`) that a session exists, so anonymous visitors make no
  refresh request.
- Rotation with reuse detection by `family_id`; a replay within
  `REFRESH_REUSE_GRACE_SECONDS` (15) is served the family's live token. The client
  takes a Web Lock so one tab renews. `POST /auth/refresh` takes no body and no
  header; every failure is one 401 that clears the cookie. Logout revokes the
  family. Refresh requests use plain `axios`, never `apiClientBase` (whose 401
  interceptor would loop).
- **Ending a session is immediate, and per session** (`libs.sessions`). The access token's `sid` is its refresh token family.
  `AuthService._end_family` is the only way to end one: Postgres, then the
  Redis list, then the `session_revoked` event, in that order. rest_api checks
  the list in `get_current_user`; anything new that accepts an access token must
  check it too. The gateway checks **after** registering the socket, or a
  session ending in between would be missed, and rechecks every minute, because
  the event can be lost. Never close by user id: the demo is
  one account shared by every visitor. Redis failing allows the request.
- `SessionWatch` renews two minutes before `exp`; a 401 is retried once behind a
  renewal; a 1008 close renews and reconnects, once per outage. **Only a refusal
  ends a session** (`sessionIsOver()`: the server clears `rain_session` when it
  refuses), so a 429, a 5xx or no answer does not sign anyone out.
- `auth/sessionStore.ts` owns the readable cookies; a tab whose browser signed in as
  someone else reloads (`tabIsStale`). A sign-in waits for the last sign-out
  (`signedOut`), whose answer clears the cookies. `shared/session.ts` is how module-scope
  code (interceptor, socket) reaches `logout` (`onSessionExpired`,
  `onSessionRenewed`). The expiry reason goes in `sessionStorage`.
- Sign-in answers 401 for an unknown account and a wrong password alike, checked
  against `DUMMY_PASSWORD_HASH` so timing agrees. Validator messages are one
  readable sentence naming every failing rule; 422s never echo the input.
- Rate limits (`libs.rate_limit`, fixed window in Redis, a Redis failure
  allows): login per account per address plus an account-wide cap, register,
  refresh (as a route dependency, so a 429 never clears the cookie), demo login,
  uploads, `PATCH /users/me`, websocket messages. The client address is
  `X-Real-IP`, never `X-Forwarded-For`; anything put in front of the edge must
  keep that true. `RATE_LIMIT_ENABLED` is off only in `docker-compose.yml`.

## Traps, each of which has bitten

- **When the server says 401 or 1008, do not re-check the token's `exp`.** The
  client's only evidence about a token is the `exp` inside it, and a rejection
  is a server contradicting exactly that. `refreshSession({ force: true })`
  skips the freshness short-circuit for this reason: without it the renewal
  hands back the refused token, the retry fails identically, and on the REST
  path the session ends with a valid refresh cookie unused. A browser clock a
  few minutes slow causes it; so does a rotated `SECRET_KEY`.
- **A renewal that does not help must not be repeated.** A gateway refusing a
  freshly minted token is an outage, not an expiry. The websocket forces one
  renewal per outage, resets it on a successful connect, and otherwise falls
  through to normal backoff, or every reconnect spends a refresh token.
- **A session ending while the app is open must say so.** The interceptor and the socket's `onclose` are module scope and cannot call `logout`; they meet `SessionWatch` through `shared/session.ts`. A 401 from `/auth/login` is an answer, not an expiry (`AUTH_ROUTES`); the reason goes in `sessionStorage` because `RequireAuth` redirects before a query parameter would be read.
- **The sign-in form shows one message for both** (`loginErrorText`), or it tells anyone which addresses have accounts.
