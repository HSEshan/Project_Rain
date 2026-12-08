import { create } from "zustand";
import { getReadStates, markChannelRead } from "./channelApiClient";
import { useMessageStore } from "./messageStore";
import { eventBus } from "../utils/EventBus";
import { onResync } from "./resync";
import {
  EventAction,
  EventType,
  eventTargetId,
  type EventPayload,
} from "../utils/eventType";

/**
 * Which conversations have something you have not seen.
 *
 * The server holds a read position per channel member (`last_read_at`); this
 * store mirrors it and keeps it current between fetches: a message from
 * someone else in a channel you are not looking at adds one, and looking at a
 * channel marks it read up to the newest message shown. Your own messages
 * never make a channel unread.
 */
export interface ChannelRead {
  lastReadAt: string;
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
  /** Mark read up to `upTo` (an ISO time), locally now and on the server soon. */
  markRead: (channelId: string, upTo?: string) => void;
  reset: () => void;
}

// The first mark goes out at once, so leaving straight after opening a
// conversation still records it. Marks within the next MARK_DELAY_MS coalesce
// into one trailing request: a busy channel on screen marks on every message.
const MARK_DELAY_MS = 1500;
const cooling = new Map<string, { upTo?: string; queued: boolean; timer: number }>();

function send(channelId: string, upTo?: string) {
  markChannelRead(channelId, upTo).catch((error) =>
    console.error("Failed to mark channel read", error)
  );
  const entry = {
    upTo: undefined as string | undefined,
    queued: false,
    timer: window.setTimeout(() => {
      cooling.delete(channelId);
      if (entry.queued) send(channelId, entry.upTo);
    }, MARK_DELAY_MS),
  };
  cooling.set(channelId, entry);
}

const later = (a?: string | null, b?: string | null) =>
  !a ? b ?? undefined : !b ? a : Date.parse(a) >= Date.parse(b) ? a : b;

export const useReadStore = create<ReadStore>((set, get) => ({
  reads: {},
  activeChannelId: null,
  selfId: null,

  setSelfId: (selfId) => set({ selfId }),

  setActiveChannel: (activeChannelId) => set({ activeChannelId }),

  fetchReadStates: async () => {
    try {
      const states = await getReadStates();
      const reads: Record<string, ChannelRead> = {};
      for (const s of states) {
        reads[s.channel_id] = {
          lastReadAt: s.last_read_at,
          lastMessageAt: s.last_message_at,
          unread: s.unread_count,
        };
      }
      // The channel on screen is read whatever the server last heard
      const active = get().activeChannelId;
      if (active && reads[active]) reads[active].unread = 0;
      set({ reads });
    } catch (error) {
      // Unread marks are a hint; a failed refresh keeps the last ones
      console.error("Failed to fetch read states", error);
    }
  },

  markRead: (channelId, upTo) => {
    const current = get().reads[channelId];
    const at = upTo ?? new Date().toISOString();
    const alreadyRead =
      current &&
      current.unread === 0 &&
      Date.parse(current.lastReadAt) >= Date.parse(at);
    set((state) => ({
      reads: {
        ...state.reads,
        [channelId]: {
          lastMessageAt: current?.lastMessageAt ?? null,
          lastReadAt: later(current?.lastReadAt, at) ?? at,
          unread: 0,
        },
      },
    }));
    if (alreadyRead) return;

    const entry = cooling.get(channelId);
    if (entry) {
      entry.queued = true;
      entry.upTo = upTo === undefined ? undefined : later(entry.upTo, upTo);
      return;
    }
    send(channelId, upTo);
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
  const mine = event.sender_id === store.selfId;

  if (isLooking(channelId) || mine) {
    // Sending is reading: you have seen everything up to your own message.
    useReadStore.setState((state) => ({
      reads: {
        ...state.reads,
        [channelId]: {
          lastReadAt: later(current?.lastReadAt, event.timestamp) ?? event.timestamp,
          lastMessageAt: later(current?.lastMessageAt, event.timestamp) ?? null,
          unread: 0,
        },
      },
    }));
    if (!mine) store.markRead(channelId, event.timestamp);
    return;
  }

  useReadStore.setState((state) => ({
    reads: {
      ...state.reads,
      [channelId]: {
        lastReadAt: current?.lastReadAt ?? new Date(0).toISOString(),
        lastMessageAt: later(current?.lastMessageAt, event.timestamp) ?? null,
        unread: (current?.unread ?? 0) + 1,
      },
    },
  }));
});

// Read in another tab: count only what this tab holds after that point.
eventBus.on(EventType.NOTIFICATION, (event: EventPayload) => {
  const metadata = event.metadata as
    | { action?: string; channel_id?: string; last_read_at?: string }
    | undefined;
  if (metadata?.action !== EventAction.READ_STATE_UPDATED) return;
  const { channel_id: channelId, last_read_at: readAt } = metadata;
  if (!channelId || !readAt) return;

  const store = useReadStore.getState();
  const current = store.reads[channelId];
  if (current && Date.parse(current.lastReadAt) > Date.parse(readAt)) return;

  // History is paged, so this tab may hold only the newest page. If what it
  // holds does not reach back to the read point, a count over it would be too
  // low; ask the server for the real one instead.
  if (!useMessageStore.getState().holdsSince(channelId, readAt)) {
    void store.fetchReadStates();
    return;
  }

  const after = Date.parse(readAt);
  const newer = useMessageStore
    .getState()
    .getChannelMessages(channelId)
    .filter(
      (m) => m.sender_id !== store.selfId && Date.parse(m.created_at) > after
    ).length;
  useReadStore.setState((state) => ({
    reads: {
      ...state.reads,
      [channelId]: {
        lastReadAt: readAt,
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

onResync(() => {
  void useReadStore.getState().fetchReadStates();
});
