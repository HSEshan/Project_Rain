# Frontend

React 19, TypeScript, Vite, Tailwind and Zustand. It is one part of the stack in
the [main README](../README.md), which starts everything at
http://localhost:8080. This page is for working on the frontend alone.

```bash
npm ci
npm run dev      # Vite on :5173; the API and the websocket need the stack
npm run lint
npm test
npm run build    # type check, then the production bundle
npm run types    # rewrite src/generated/api.ts from contract/openapi.json
```

`src/` has one folder per feature (`guild`, `friends`, `messages`, `voice`, ...),
each with its components, its state and its API calls. Two folders are shared:

| Folder | What is in it |
|---|---|
| `shared/` | What more than one feature uses: buttons and dialogs, messages, unread counts, users, the session, the HTTP client |
| `realtime/` | The websocket, and the bus that hands its events to the features |

`src/generated/` comes from the backend's own types. Never edit it by hand.

`scripts/capture-screenshots.mjs` takes the landing page's screenshots from a
running stack.
