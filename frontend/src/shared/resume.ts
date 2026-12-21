import type { ChangeFeed } from "./messageApiClient";

/**
 * Asking the gateway what was missed, over the socket that just reconnected
 * (`backend/ws_gateway/src/websocket/resume.py`). One frame for every open
 * channel instead of a request each.
 */

/** channelId -> its changes. A channel left out is one to ask rest_api about. */
export type ResumeFeeds = Record<string, ChangeFeed>;

/** The gateway reads no more than this; the rest go to rest_api. */
const MAX_RESUME_CHANNELS = 100;
/** Longer than the gateway spends on it, so its own answer arrives first. */
const RESUME_WAIT_MS = 3000;

let settle: ((feeds: ResumeFeeds) => void) | null = null;

/** Never rejects. No answer in time is an answer with no channels in it. */
export function askToResume(
  send: (frame: string) => void,
  cursors: Record<string, number>
): Promise<ResumeFeeds> {
  resumeAnswered({});
  const asked = Object.entries(cursors).slice(0, MAX_RESUME_CHANNELS);
  if (asked.length === 0) return Promise.resolve({});
  return new Promise((resolve) => {
    const timer = setTimeout(() => resumeAnswered({}), RESUME_WAIT_MS);
    settle = (feeds) => {
      clearTimeout(timer);
      resolve(feeds);
    };
    send(
      JSON.stringify({ event_type: "resume", cursors: Object.fromEntries(asked) })
    );
  });
}

/** The gateway answered, or (with nothing) the socket closed before it did. */
export function resumeAnswered(feeds: ResumeFeeds): void {
  settle?.(feeds);
  settle = null;
}
