import type { ChannelParticipantResponse, ReadState } from "./channelApiClient";
import type { Channel } from "./types";
import type { User } from "./userStore";
import type { FriendRequest } from "../friends/queries";
import type { GuildInvite } from "../guild/apiClient";
import type { Guild } from "../guild/types";

export interface SnapshotLists {
  friends: User[];
  incoming_requests: FriendRequest[];
  outgoing_requests: FriendRequest[];
  guilds: Guild[];
  guild_invites: GuildInvite[];
}

/**
 * What the gateway sends in `READY`, the first frame on every socket. The same
 * shapes as the REST routes it stands in for
 * (`backend/ws_gateway/src/websocket/snapshot.py`).
 */
export interface Snapshot {
  channels: Channel[];
  read_states: ReadState[];
  /** The other people in each DM and group DM. */
  participants: ChannelParticipantResponse;
  /** Who is in each call, for every channel that can hold one. */
  voice_rosters: Record<string, string[]>;
  /** Missing from a gateway older than this tab. */
  lists?: SnapshotLists;
}

/**
 * How long the first load waits for a snapshot before asking rest_api. Longer
 * than the gateway spends on one, so its own "no snapshot" arrives first.
 */
const SNAPSHOT_WAIT_MS = 3000;

const handlers = new Set<(snapshot: Snapshot) => void>();
/** The wait for the first snapshot, while there is one, and how to end it. */
let expected: Promise<Snapshot | null> | null = null;
let settle: (snapshot: Snapshot | null) => void = () => {};

/** Stores subscribe at module scope, as they do to `onResync`. */
export function onSnapshot(handler: (snapshot: Snapshot) => void): () => void {
  handlers.add(handler);
  return () => handlers.delete(handler);
}

export function applySnapshot(snapshot: Snapshot): void {
  handlers.forEach((handler) => handler(snapshot));
  settle(snapshot);
}

/** The gateway had none to send, or the socket closed before one came. */
export function snapshotUnavailable(): void {
  settle(null);
}

/** The snapshot, once it is in the stores; null when the caller must fetch. */
export function waitForSnapshot(): Promise<Snapshot | null> {
  expected ??= new Promise((resolve) => {
    const timer = setTimeout(() => settle(null), SNAPSHOT_WAIT_MS);
    settle = (snapshot) => {
      clearTimeout(timer);
      expected = null;
      settle = () => {};
      resolve(snapshot);
    };
  });
  return expected;
}

/** For a list's `queryFn`: a page load takes it from the snapshot if it can. */
export const fromSnapshot =
  <T>(pick: (lists: SnapshotLists) => T, read: () => Promise<T>) =>
  async (context: { signal: AbortSignal }): Promise<T> => {
    if (expected) {
      // Read only here: a query whose signal was read is cancelled whenever
      // nothing on screen uses it, and an ordinary read should finish.
      const { signal } = context;
      const lists = (await expected)?.lists;
      // Signed out while waiting: asking now would fail
      signal.throwIfAborted();
      if (lists) return pick(lists);
    }
    return read();
  };
