import type { ReadState } from "./channelApiClient";
import type { Channel } from "./types";

/**
 * What the gateway sends in `READY`, the first frame on every socket. The same
 * shapes as the REST routes it stands in for
 * (`backend/ws_gateway/src/websocket/snapshot.py`).
 */
export interface Snapshot {
  channels: Channel[];
  read_states: ReadState[];
  /** The other people in each DM and group DM. */
  participants: Record<string, string[]>;
  /** Who is in each call, for every channel that can hold one. */
  voice_rosters: Record<string, string[]>;
}

/**
 * How long the first load waits for a snapshot before asking rest_api. Longer
 * than the gateway spends on one, so its own "no snapshot" arrives first.
 */
const SNAPSHOT_WAIT_MS = 3000;

const handlers = new Set<(snapshot: Snapshot) => void>();
const waiting = new Set<(applied: boolean) => void>();

/** Stores subscribe at module scope, as they do to `onResync`. */
export function onSnapshot(handler: (snapshot: Snapshot) => void): () => void {
  handlers.add(handler);
  return () => handlers.delete(handler);
}

const settle = (applied: boolean) => {
  const resolvers = [...waiting];
  waiting.clear();
  resolvers.forEach((resolve) => resolve(applied));
};

let applied = 0;

/**
 * Call before a fetch; the result says whether its answer is now out of date.
 * One asked for before a snapshot can arrive after it and would undo it. Nothing
 * is lost by dropping it: a change too late for the snapshot has an event
 * following, and that event fetches again.
 */
export function watchForSnapshot(): () => boolean {
  const before = applied;
  return () => applied !== before;
}

export function applySnapshot(snapshot: Snapshot): void {
  applied += 1;
  handlers.forEach((handler) => handler(snapshot));
  settle(true);
}

/** The gateway had none to send, or the socket closed before one came. */
export function snapshotUnavailable(): void {
  settle(false);
}

/** True once a snapshot is in the stores; false when the caller must fetch. */
export function waitForSnapshot(): Promise<boolean> {
  return new Promise((resolve) => {
    const timer = setTimeout(() => finish(false), SNAPSHOT_WAIT_MS);
    const finish = (applied: boolean) => {
      clearTimeout(timer);
      waiting.delete(finish);
      resolve(applied);
    };
    waiting.add(finish);
  });
}
