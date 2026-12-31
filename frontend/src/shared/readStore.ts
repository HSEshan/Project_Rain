import { create } from "zustand";
import {
  getReadStates,
  markChannelRead,
  type ReadState,
} from "./channelApiClient";
import { useMessageStore } from "./messageStore";
import { eventBus } from "../realtime/EventBus";
import { onResync } from "./resync";
import { onSnapshot } from "./snapshot";
import {
  EventAction,
  EventType,
  type EventPayload,
} from "../realtime/eventType";

/**
 * Which conversations have something you have not seen.
 *
 * The server holds a read position per channel member, a message number
 * (`last_read_seq`); this store mirrors it and keeps it current between
 * fetches: a message from someone else in a channel you are not looking at
 * adds one, and looking at a channel marks it read up to the newest message
 * shown. Your own messages never make a channel unread.
 */
interface ChannelRead {
  /** Every message numbered at or below this has been read. */
  lastReadSeq: number;
  /** The highest message number seen. Live messages can arrive out of order. */
  newestSeq: number;
  /** Anyone's newest message. What orders the conversation list. */
  lastMessageAt: string | null;
  unread: number;
}

interface ReadStore {
  reads: Record<string, ChannelRead>;
  /** The channel on screen, if the tab is visible. Messages there are read. */
  activeChannelId: string | null;
  selfId: string | null;

  setSelfId: (id: string | null) => void;
  setActiveChannel: (channelId: string | null) => void;
  fetchReadStates: () => Promise<void>;
  /** Mark read up to message `seq`, or everything when omitted, locally now
   * and on the server soon. */
  markRead: (channelId: string, seq?: number) => void;
  reset: () => void;
}

// The first mark goes out at once, so leaving straight after opening a
// conversation still records it. Marks within the next MARK_DELAY_MS coalesce
// into one trailing request: a busy channel on screen marks on every message.
const MARK_DELAY_MS = 1500;
interface Cooling {
  queued: boolean;
  /** Highest number queued; undefined with `queued` means "everything". */
  seq?: number;
  everything: boolean;
  timer: number;
}
const cooling = new Map<string, Cooling>();

// The server has counted everything through its last message. Above that
// point only actual deliveries count: edits and deletes take numbers too.
const live = new Map<string, { through: number; numbers: Set<number> }>();

// Only the latest refresh may answer, even across an account change.
interface Refresh {
  marked: Set<string>;
  arrivals: Map<string, number[]>;
}
let refreshing: Refresh | undefined;

function readThrough(channelId: string, seq: number) {
  refreshing?.marked.add(channelId);
  const entry = live.get(channelId);
  if (!entry) return;
  for (const n of entry.numbers) if (n <= seq) entry.numbers.delete(n);
  if (!entry.numbers.size) live.delete(channelId);
}

function send(channelId: string, seq?: number) {
  markChannelRead(channelId, seq).catch((error) =>
    console.error("Failed to mark channel read", error)
  );
  const entry: Cooling = {
    queued: false,
    everything: false,
    timer: window.setTimeout(() => {
      cooling.delete(channelId);
      if (entry.queued) send(channelId, entry.everything ? undefined : entry.seq);
    }, MARK_DELAY_MS),
  };
  cooling.set(channelId, entry);
}

const later = (a?: string | null, b?: string | null) =>
  !a ? b ?? undefined : !b ? a : Date.parse(a) >= Date.parse(b) ? a : b;

function fromServer(states: ReadState[], active: string | null) {
  const reads: Record<string, ChannelRead> = {};
  for (const s of states) {
    reads[s.channel_id] = {
      lastReadSeq: s.last_read_seq,
      newestSeq: s.last_message_seq,
      lastMessageAt: s.last_message_at,
      unread: s.unread_count,
    };
  }
  // The channel on screen is read whatever the server last heard
  if (active && reads[active]) reads[active].unread = 0;
  return reads;
}

export const useReadStore = create<ReadStore>((set, get) => ({
  reads: {},
  activeChannelId: null,
  selfId: null,

  setSelfId: (selfId) => set({ selfId }),

  setActiveChannel: (activeChannelId) => set({ activeChannelId }),

  fetchReadStates: async () => {
    const request: Refresh = { marked: new Set(), arrivals: new Map() };
    refreshing = request;
    try {
      const states = await getReadStates();
      if (refreshing !== request) return;
      const reads = fromServer(states, null);
      // A response can include some or all of the messages delivered while
      // it was out. Keep only the ones beyond the server's count.
      const local = get().reads;
      // A local read already cleared the badge and counted later messages.
      for (const id of request.marked) {
        if (reads[id] && reads[id].lastReadSeq > local[id].lastReadSeq) {
          request.marked.delete(id);
        } else {
          reads[id] = { ...local[id] };
          request.arrivals.delete(id);
        }
      }
      for (const id of live.keys()) {
        if (!request.marked.has(id)) live.delete(id);
      }
      for (const [id, delivered] of request.arrivals) {
        const current = local[id];
        const server = reads[id];
        const through = Math.max(server?.newestSeq ?? 0, server?.lastReadSeq ?? 0);
        const numbers = new Set(delivered.filter((n) => n > through));
        if (!numbers.size) continue;
        live.set(id, { through, numbers });
        reads[id] = {
          lastReadSeq: server?.lastReadSeq ?? current.lastReadSeq,
          newestSeq: Math.max(current.newestSeq, through),
          lastMessageAt: later(current.lastMessageAt, server?.lastMessageAt) ?? null,
          unread: (server?.unread ?? 0) + numbers.size,
        };
      }
      // The channel on screen is read whatever the server last heard
      const active = get().activeChannelId;
      if (active && reads[active]) reads[active].unread = 0;
      set({ reads });
    } catch (error) {
      // Unread marks are a hint; a failed refresh keeps the last ones
      console.error("Failed to fetch read states", error);
    } finally {
      if (refreshing === request) refreshing = undefined;
    }
  },

  markRead: (channelId, seq) => {
    const current = get().reads[channelId];
    const upTo = seq ?? current?.newestSeq ?? 0;
    readThrough(channelId, upTo);
    // Live numbers include deleted messages for deduplication. Prefer the
    // surviving messages when we hold the whole interval after a partial read.
    const unread = current && upTo < current.newestSeq
      ? heldUnread(channelId, Math.max(current.lastReadSeq, upTo)) ??
        live.get(channelId)?.numbers.size ?? 0
      : 0;
    const alreadyRead =
      current &&
      current.unread === 0 &&
      seq !== undefined &&
      current.lastReadSeq >= seq;
    set((state) => ({
      reads: {
        ...state.reads,
        [channelId]: {
          lastReadSeq: Math.max(current?.lastReadSeq ?? 0, upTo),
          newestSeq: Math.max(current?.newestSeq ?? 0, upTo),
          lastMessageAt: current?.lastMessageAt ?? null,
          unread,
        },
      },
    }));
    if (alreadyRead) return;

    const entry = cooling.get(channelId);
    if (entry) {
      entry.queued = true;
      if (seq === undefined) entry.everything = true;
      else entry.seq = Math.max(entry.seq ?? 0, seq);
      return;
    }
    send(channelId, seq);
  },

  reset: () => {
    cooling.forEach((entry) => window.clearTimeout(entry.timer));
    cooling.clear();
    live.clear();
    refreshing = undefined;
    set({ reads: {}, activeChannelId: null, selfId: null });
  },
}));

/** Unread count for one channel, 0 when unknown. */
export const useUnread = (channelId: string) =>
  useReadStore((state) => state.reads[channelId]?.unread ?? 0);

const isLooking = (channelId: string) =>
  useReadStore.getState().activeChannelId === channelId &&
  document.visibilityState === "visible";

eventBus.on(EventType.MESSAGE, (event: EventPayload) => {
  const channelId = event.target_id;
  const store = useReadStore.getState();
  const current = store.reads[channelId];
  const seq = (event.metadata as { seq?: number } | undefined)?.seq;
  const entry = live.get(channelId);
  const through = entry?.through ?? current?.newestSeq ?? 0;
  if (
    seq !== undefined &&
    (seq <= through || seq <= (current?.lastReadSeq ?? 0) || entry?.numbers.has(seq))
  ) {
    return;
  }

  const mine = event.sender_id === store.selfId;
  const newestSeq = Math.max(current?.newestSeq ?? 0, seq ?? 0);
  const lastMessageAt = later(current?.lastMessageAt, event.timestamp) ?? null;

  if (mine || isLooking(channelId)) {
    // markRead moves the read position and tells the server. Moving it here
    // first would make markRead find the message already read and skip both.
    useReadStore.setState((state) => ({
      reads: {
        ...state.reads,
        [channelId]: {
          lastReadSeq: current?.lastReadSeq ?? 0,
          newestSeq,
          lastMessageAt,
          unread: current?.unread ?? 0,
        },
      },
    }));
    store.markRead(channelId, seq);
    return;
  }

  if (seq !== undefined) {
    const numbers = entry?.numbers ?? new Set<number>();
    numbers.add(seq);
    if (refreshing) {
      const delivered = refreshing.arrivals.get(channelId) ?? [];
      delivered.push(seq);
      refreshing.arrivals.set(channelId, delivered);
    }
    live.set(channelId, { through, numbers });
  }
  useReadStore.setState((state) => ({
    reads: {
      ...state.reads,
      [channelId]: {
        lastReadSeq: current?.lastReadSeq ?? 0,
        newestSeq,
        lastMessageAt,
        unread: (current?.unread ?? 0) + 1,
      },
    },
  }));
});

/**
 * Messages from others after `readSeq` that this tab holds, or undefined when
 * it cannot know. History is paged, so this tab may hold only the newest page.
 * If what it holds does not reach back to the read point, a count over it
 * would be too low; the caller asks the server for the real one instead. The
 * same goes for the other end, while messages missed offline are on their way.
 */
function heldUnread(channelId: string, readSeq: number): number | undefined {
  const messages = useMessageStore.getState();
  if (!messages.holdsAfter(channelId, readSeq)) return undefined;
  const newestSeq = useReadStore.getState().reads[channelId]?.newestSeq ?? 0;
  if ((messages.cursor[channelId] ?? 0) < newestSeq) return undefined;
  const selfId = useReadStore.getState().selfId;
  return messages
    .getChannelMessages(channelId)
    .filter((m) => m.sender_id !== selfId && m.seq > readSeq).length;
}

// A deleted message is no longer unread. The server's count already leaves
// tombstones out, so recount the way a read in another tab does. Registered
// after messageStore's handler, so the message is gone from it by now.
eventBus.on(EventType.MESSAGE_UPDATE, (event: EventPayload) => {
  const metadata = event.metadata as
    | { action?: string; seq?: number; change_seq?: number }
    | undefined;
  if (metadata?.action !== EventAction.MESSAGE_DELETED) return;
  const channelId = event.target_id;
  const store = useReadStore.getState();
  const current = store.reads[channelId];
  if (!current) return;
  const messages = useMessageStore.getState();
  const ids = messages.byChannel[channelId] ?? [];
  const last = messages.messages[ids[ids.length - 1]];
  // Keep newestSeq as the high water mark for duplicate deliveries.
  if (
    metadata.seq !== undefined &&
    metadata.seq > (last?.seq ?? 0) &&
    (messages.cursor[channelId] ?? 0) >= Math.max(current.newestSeq, metadata.change_seq ?? 0) &&
    (last || messages.older[channelId] === null)
  ) {
    useReadStore.setState((state) => ({
      reads: {
        ...state.reads,
        [channelId]: { ...current, lastMessageAt: last?.created_at ?? null },
      },
    }));
  }
  // Nothing counted, or the message was before the read point: no change
  if (!current.unread) return;
  if (typeof metadata.seq === "number" && metadata.seq <= current.lastReadSeq) return;

  const newer = heldUnread(channelId, current.lastReadSeq);
  if (newer === undefined) {
    void store.fetchReadStates();
    return;
  }
  if (newer >= current.unread) return;
  useReadStore.setState((state) => ({
    reads: { ...state.reads, [channelId]: { ...state.reads[channelId], unread: newer } },
  }));
});

// Read in another tab: count only what this tab holds after that point.
eventBus.on(EventType.NOTIFICATION, (event: EventPayload) => {
  const metadata = event.metadata as
    | { action?: string; channel_id?: string; last_read_seq?: number }
    | undefined;
  if (metadata?.action !== EventAction.READ_STATE_UPDATED) return;
  const { channel_id: channelId, last_read_seq: readSeq } = metadata;
  if (!channelId || readSeq === undefined) return;

  const store = useReadStore.getState();
  const current = store.reads[channelId];
  if (current && current.lastReadSeq >= readSeq) return;

  const newer = heldUnread(channelId, readSeq);
  if (newer === undefined) {
    void store.fetchReadStates();
    return;
  }
  readThrough(channelId, readSeq);
  useReadStore.setState((state) => ({
    reads: {
      ...state.reads,
      [channelId]: {
        lastReadSeq: readSeq,
        newestSeq: Math.max(current?.newestSeq ?? 0, readSeq),
        lastMessageAt: current?.lastMessageAt ?? null,
        unread: Math.min(current?.unread ?? 0, newer),
      },
    },
  }));
});

// Coming back to a tab that was showing a channel is reading it.
document.addEventListener("visibilitychange", () => {
  const { activeChannelId, reads, markRead } = useReadStore.getState();
  if (document.visibilityState !== "visible" || !activeChannelId) return;
  if (reads[activeChannelId]?.unread) markRead(activeChannelId);
});

onResync((snapshotApplied) => {
  if (!snapshotApplied) void useReadStore.getState().fetchReadStates();
});

onSnapshot(({ read_states }) => {
  // It counts everything delivered before it, and a refresh still out is older
  live.clear();
  refreshing = undefined;
  const { activeChannelId } = useReadStore.getState();
  useReadStore.setState({ reads: fromServer(read_states, activeChannelId) });
});
