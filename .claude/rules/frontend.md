---
paths:
  - "frontend/**"
---

# Frontend conventions

**Design system.** Tokens live in `tailwind.config.js` and are named by job:

| Token | Use |
|---|---|
| `canvas`, `surface`, `raised` | Page, side panels and cards, what floats (dialogs, menus) |
| `line`, `line-strong` | Hairlines; `line` is also the selected and hover fill. A bare `border` is `line` |
| `white`, `mist`, `fog`, `muted` | Text, brightest first. `muted` is the dimmest text allowed |
| `accent` | Rain cyan: the logo and the one main action of a view, nothing else |
| `live`, `danger`, `warn` | Live or in a call; failed, muted, leaving, deleting; reconnecting. White means unread |
| `rounded-control`, `rounded-card`, `rounded-full` | The only radii |

- **Never a state by colour alone**: a ring, an icon or a word goes with it. Hang up is solid `danger`, muted is a tint, so the two never look alike.
- **Style through `shared/`** (`Button`, `Input`/`Textarea`, `Avatar`, `Badge`, `Modal`, `EmptyState`, `Spinner`, `ViewHeader`, `SidePanel`), not with new one-off class strings. No raw Tailwind palette colours (`red-300`), gradients, glow or blur; shadows only on what floats.
- **Text keeps 4.5:1 on its surface.** `muted` on `line` (a selected row) does not: use `fog`.
- Inter is self-hosted (`src/assets/fonts`, a Latin subset, weights 400 to 600, with the `cv01`, `ss03`, `zero` features). `font-medium` is 510 and `font-semibold` 590; nothing is bolder. Mono is for code-like labels, not for times.
- **Responsive layout is three breakpoints.** Below `lg` the nav rail becomes a fixed bottom bar and the secondary sidebar becomes a drawer (`SidePanel` + `uiStore`); below `xl` the guild members list becomes a right-hand drawer. `ViewHeader` owns the only control that opens the side panel, so no view manages the drawer itself.
- **The menu button only exists when there is a drawer to open.** `SidePanel` reports itself to `uiStore.hasPanel` on mount, and `ViewHeader` renders the button off that. Home and the guild picker have no panel, and a button that opened nothing was the first thing a phone showed. A `SidePanel` with `inline` renders as the page itself below `lg` instead of a drawer: the guild channel list does this when no channel is picked, because as a closed drawer beside "No channel selected" there was no way into a guild on a phone.
- **The bottom bar carries your own profile** (avatar slot, `lg:hidden`), or the bio could only be edited from a desktop.
- **A timestamp never wraps.** `whitespace-nowrap` and `shrink-0` on the time, `truncate` on the name. The grouped-message gutter is one avatar (32px) wide, so it shows the time without AM/PM (`shortTimeLabel`) and the full time in `title`. `Modal` is capped at `90dvh` and scrolls.
- Avatars are initials on a quiet colour hashed from the **user id**, so one person is the same colour in every list.
- **Copy is plain and factual.** Describe what the system does; do not sell it. No em dashes anywhere in user-facing text. The landing page states facts and lets them land, so avoid lines that editorialise about other people's architecture.
- Motion is small: a short fade for things that open, nothing on scroll, `prefers-reduced-motion` respected globally in `index.css`.
- Routes: public `/`, `/login`; authenticated shell is `MainLayout` (initializer + WS + `Sidebar` + `Outlet`).
- Guild chat route: `/guild/:guildId/channel/:channelId`.
- **Response shapes and enums are generated; never write one by hand.** After changing a route, a response model or an event enum:
  `docker compose run --rm --no-deps -v "$(pwd):/repo" -w /repo rest_api python backend/export_contract.py`
  (rebuild `rest_api` first if `libs` changed), then `npm run types` in `frontend/`. Commit `contract/openapi.json` and
  `src/generated/api.ts`; CI fails when either is out of date. Feature files export aliases (`Guild`, `Message`, `Channel`), so import those.
  `READY` and `RESUMED` are gateway frames, not events: `FrameType` in `realtime/eventType.ts`, by hand. So is `Snapshot`.
- Non-JSX modules are `.ts`. Do not add a `.tsx` that has no JSX in it.
- **External links use `Button href=`, not `to=`.** `to` renders a react-router `Link`, which would try to resolve an absolute URL as a route. `href` renders an anchor with `target="_blank"` and `rel="noreferrer noopener"`.
- **A new nav surface worth explaining should get a `data-tour` id** and a step in `src/tour/steps.ts`. A step whose target never appears is skipped rather than stalling the tour.
- **Every tour step needs a `route`.** A step that only moves the spotlight while the page behind it stays put reads as the tour having frozen; the app has to visibly arrive at the thing being described. Route matching is exact, not a prefix, so Back navigates too.
- User-visible errors: do not swallow into `console.error` + empty arrays for mutations. A failed read is an error with a retry, never an empty list.
- **Server lists where the latest state wins live in TanStack Query** (friends, guilds, invites, members, channels), in a `queries.ts` per feature. An event calls `readAgain(key)` from `shared/queryClient.ts`, never
  `invalidateQueries` alone: during a first load that joins the running read, whose answer can be from before the
  change. `AppInitializer`
  calls `distrustCache()` before anything subscribes, because nothing marks a list stale while the signed-in shell is unmounted. **Every sign-in calls
  `resetAllStores()`**, not only sign-out. Zustand is for client state.
  Code outside `MainLayout` (`LoginForm`, `InvitePage`) imports queries with `await import()`, or the public bundle
  grows by 30 kB. After `await readAgain(key)` the cache can still hold the old list if a newer read cut it short:
  mark what depends on it stale before waiting. Channels (`shared/channelQueries.ts`) come in the snapshot, so only
  `AppInitializer` may start their read; every other hook is `enabled: false`. Tests render with `{ wrapper: Queries }` from `test/queries.tsx`.
- After any REST mutation that creates a channel, membership, or friend: **update or refetch the relevant store or query**. Do not assume `AppInitializer` will run again.

## Traps, each of which has bitten

- **Never catch an `AxiosError` and rethrow `new Error("...")`.** The new error
  has no `.response`, so `shared/errors.ts` cannot see the status or FastAPI's
  `detail` and falls through to its no-response branch. That is how **every**
  failed signup and login came to read "Cannot reach the server. Check your
  connection.", a taken username and a rejected password included. An api client
  makes the request; `errorText` decides the wording. One place.
- **Text boxes are 16 px on touch screens** (`index.css`): iPhones zoom in on anything smaller and stay zoomed, so the page slides sideways.
