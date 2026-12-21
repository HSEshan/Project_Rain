import { create } from "zustand";
import {
  getReadStates,
  markChannelRead,
  type ReadState,
} from "./channelApiClient";
import { useMessageStore } from "./messageStore";
import { eventBus } from "../utils/EventBus";
import { onResync } from "./resync";
import { onSnapshot, watchForSnapshot } from "./snapshot";
import {
  EventAction,
  EventType,
  eventTargetId,
  type EventPayload,
} from "../utils/eventType";

/**
 * Which conversations have something you have not seen.
 *
 * The server holds a read position per channel member, a message number
 * (`last_read_seq`); this store mirrors it and keeps it current between
 * fetches: a message from someone else in a channel you are not looking at
 * adds one, and looking at a channel marks it read up to the newest message
 * shown. Your own messages never make a channel unread.
 */
export interface ChannelRead {
  /** Every message numbered at or below this has been read. */
  lastReadSeq: number;
  /** The newest message this store has accounted for, read or counted. A
   * live message at or below it is a copy and changes nothing. */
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
    const outdated = watchForSnapshot();
    try {
      const states = await getReadStates();
      if (outdated()) return;
      set({ reads: fromServer(states, get().activeChannelId) });
    } catch (error) {
      // Unread marks are a hint; a failed refresh keeps the last ones
      console.error("Failed to fetch read states", error);
    }
  },

  markRead: (channelId, seq) => {
    const current = get().reads[channelId];
    const upTo = seq ?? current?.newestSeq ?? 0;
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
          unread: 0,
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
  const channelId = eventTargetId(event);
  const store = useReadStore.getState();
  const current = store.reads[channelId];
  const seq = (event.metadata as { seq?: number } | undefined)?.seq;
  // Already read or already counted: a copy, or a message older than the
  // read state this tab fetched. Either way it changes nothing here.
  if (seq !== undefined && current && seq <= current.newestSeq) return;

  const mine = event.sender_id === store.selfId;
  const newestSeq = Math.max(current?.newestSeq ?? 0, seq ?? 0);
  const lastMessageAt = later(current?.lastMessageAt, event.timestamp) ?? null;

  if (mine) {
    // Sending is reading: you have seen everything up to your own message.
    // Only locally; the server never counts your own messages anyway.
    useReadStore.setState((state) => ({
      reads: {
        ...state.reads,
        [channelId]: {
          lastReadSeq: Math.max(current?.lastReadSeq ?? 0, seq ?? 0),
          newestSeq,
          lastMessageAt,
          unread: 0,
        },
      },
    }));
    return;
  }

  if (isLooking(channelId)) {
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
    | { action?: string; seq?: number }
    | undefined;
  if (metadata?.action !== EventAction.MESSAGE_DELETED) return;
  const channelId = eventTargetId(event);
  const store = useReadStore.getState();
  const current = store.reads[channelId];
  // Nothing counted, or the message was before the read point: no change
  if (!current?.unread) return;
  if (typeof metadata.seq === "number" && metadata.seq <= current.lastReadSeq) return;

  const newer = heldUnread(channelId, current.lastReadSeq);
  if (newer === undefined) {
    void store.fetchReadStates();
    return;
  }
  if (newer >= current.unread) return;
  useReadStore.setState((state) => ({
    reads: { ...state.reads, [channelId]: { ...current, unread: newer } },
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
  const { activeChannelId } = useReadStore.getState();
  useReadStore.setState({ reads: fromServer(read_states, activeChannelId) });
});
