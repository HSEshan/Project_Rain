---
paths:
  - "backend/rest_api/src/voice/**"
  - "frontend/src/voice/**"
  - "livekit*.yaml"
---

# Voice, video and calls

Testing a call? Read `.claude/skills/voice-testing/SKILL.md` first: a test must never make sound.

## Client

- Speaking comes from `RoomEvent.ActiveSpeakersChanged`, stored as a
  `Record<string, boolean>`, set only when the speaker set changes, cleared on
  join, leave and disconnect. It describes only the room you are in.
- Volume is master times per-person, written to `element.volume` (ceiling 100%),
  kept in `localStorage` and never sent anywhere. Deafen is `element.muted` and
  restores the mute state from before it (`mutedBeforeDeafen`). Deafen owns the
  speaker icon; volume is `FiSliders`.
- Noise cancellation (`voice/noise/`, off by default) is a LiveKit processor around an AudioWorklet that runs FastEnhancer (T is "light", B is "standard"; too slow drops to the next one down).
  The browser's own filter is off while it is on. Three LiveKit traps: `restartTrack` ignores its options without a `deviceId`;
  swapping a muted microphone opens it for a moment (so wait for the unmute); `stopProcessor` can fail halfway and go on
  sending a dead track (so always restart after it).
- "Reduce noise" (`noise/incomingNoise.ts`, `reducedNoise`, off by default) filters one person's microphone as it arrives, by swapping
  the `srcObject` of their audio element: volume, deafen and echo cancellation stay on the element. Everybody shares one AudioContext,
  and one time limit in the worklet. Plain sound plays while that context is not running. Chrome needs a muted element on the raw track.
- A roster response older than the last VOICE_STATE for that channel is dropped
  (`rosterVersions`); joining reconciles at 1.5s, 3s and 6s.
- The call button lives in the view header; the strip above the composer appears
  only once a call exists; `CallDock` (in the layout flow, not fixed) carries the
  call on every other route. A call rings (`voice/incomingCall.ts`) when a DM or
  group DM roster goes from nobody to one person.

## The media server

Calls go through **LiveKit**, self-hosted. No peer-to-peer connections between browsers and no TURN server of our own: that was tried first and
never worked across real networks.

```
Click a voice channel, or start a call in a DM
  POST /api/channels/{id}/voice/join   checks membership, returns a LiveKit token (room = channel id)
  livekit-client connects to /livekit  through Caddy, signalling only
  sound and video                      WebRTC straight to LiveKit on UDP 7882, never through Redis or our services
  who is in the call                   LiveKit's webhook, then VOICE_STATE like any other event
```

| Piece | Where |
|-------|-------|
| Tokens | `rest_api/src/voice/tokens.py` |
| Join and participants | `rest_api/src/voice/routes.py`, `rest_api/src/voice/service.py` |
| Who is in a call (Redis) | `rest_api/src/voice/roster.py` |
| Webhook | `rest_api/src/voice/webhooks.py` |
| Client | `frontend/src/voice/voiceStore.ts` |
| Config | `livekit.dev.yaml`, `livekit.example.yaml` |

- **The room id is the channel id.** The channel already carries the membership that allows the join, so there is no mapping table.
- `CALLABLE_CHANNEL_TYPES` in `libs.db` says what can hold a call: guild voice, DM and group DM.
- **A voice channel and a call differ only in the UI.** A voice channel is a place with its own view; a call is a bar above the composer. A call rings
  because the first join reaches every member as `VOICE_STATE`. There is no ring or answer protocol.
- **LiveKit is the only one that says who is in a room.** The client once did, and a crash left people listed for ever. `room_started`
  clears whatever was left, and `rest_api/src/voice/reconcile.py` compares every minute.
- **Once its signature is right, the webhook always answers 2xx.** LiveKit retries from a single queue, so one event that keeps failing stops all of them.
  What cannot be handled is logged.
- Tokens are made by hand with PyJWT: an HS256 JWT with a `video` grant. The camelCase keys are LiveKit's. `canPublishSources` is the whole
  publishing policy, and LiveKit enforces it.
- **Keep `livekit-client` and the server image in step.** A newer client works only through a fallback.
- Ports: 7880 signalling, 7881 TCP fallback, 7882 UDP. Media cannot go through Caddy. Dev pins `node_ip: 127.0.0.1`.

## Camera

- `voiceStore.videos` maps a user id to their video track, yours included. A tile shows video when there is an entry, the avatar when not.
- **A camera turned off is muted, not unpublished:** listen to `TrackMuted` and `TrackUnmuted`. Our own tile is set in `toggleCamera`, because the first
  enable sends no "unmuted".
- **Clear `videos` before `connect`, not after:** other people's cameras arrive while it runs.
- `adaptiveStream` and `dynacast` keep the server's uplink small: a small tile pulls a small picture, and a call seen from another page pulls none. Capture is 540p.
- `CallDock` can turn a camera off but not on, because you cannot see yourself there. Your own picture is mirrored to you only.

## Ringing

`voice/incomingCall.ts`: a DM or group DM going from nobody to one other person shows a banner on every page, until you join, dismiss, they
leave or 30 s pass. Later joins do not ring. It imports `voiceStore` so that store handles the event first.

## Screen share

- `voiceStore.screens`, beside `videos`, because one person can do both. 1080p at 15 frames, `contentHint: "detail"`. Shared sound follows the ordinary
  audio path.
- **The browser's own "Stop sharing" bypasses our button.** `RoomEvent.LocalTrackUnpublished` is the only signal, and its handler resets `sharing`.
- Cancelling the picker is a `NotAllowedError` and shows nothing. `canShareScreen` hides the button on phones.
- `ScreenTile` shows the whole screen (`object-contain`) and is never mirrored.
- The demo account may use the camera and share a screen.

## Do not

- Send SDP or ICE through Redis, or put LiveKit inside `ws_gateway`.
- Add a second websocket protocol for calls. Extend `VOICE_STATE`.
