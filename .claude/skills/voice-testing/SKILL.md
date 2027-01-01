---
name: voice-testing
description: Test Rain's voice, camera or screen share in a browser without microphones and without making sound. Use before any call or voice channel test.
---

# Testing calls without microphones

**A test must never make sound.** The browser plays through the owner's real speakers, and a two-tab test once played a loud tone
into their headphones. So:

- Send every synthetic microphone through a `GainNode` at 0.
- Deafen every test tab straight after joining.
- A test that needs real audio levels (the speaking ring) asks the owner first.

## Setting up

- **Microphone:** before joining, replace `navigator.mediaDevices.getUserMedia` with one that returns an oscillator through a
  `MediaStreamDestination`. LiveKit treats it as an ordinary microphone.
- **Camera:** a `canvas.captureStream()`.
- **Screen:** replace `getDisplayMedia` the same way. For the browser's own "Stop sharing", use
  `track.dispatchEvent(new Event("ended"))`; `track.stop()` fires no event.
- **Two people:** two accounts, one at `localhost:8080` and one at `a.localhost:8080`, so they do not share cookies.

## Reading the result

**A tab in the background draws late.** Bring a tab to the front before reading it. Nothing showing in a hidden tab proves nothing.
