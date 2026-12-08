import { create } from "zustand";
import type { Attachment, Message } from "./types";
import { getMessagePage } from "./messageApiClient";
import { eventBus } from "../utils/EventBus";
import { onResync } from "./resync";
import {
  EventAction,
  EventType,
  eventTargetId,
  type EventPayload,
} from "../utils/eventType";

/**
 * Whether a channel's history has been read. `ready` means the server answered
 * at least once; after that a failed refetch keeps what is on screen rather
 * than turning a conversation into an error.
 */
export type HistoryStatus = "loading" | "ready" | "error";

/** Loading the page before the oldest one held. Separate from `status`: a
 * failed older page must not turn a conversation on screen into an error. */
export type OlderStatus = "idle" | "loading" | "error";

interface MessageStore {
  messages: Record<string, Message>; // messageId -> Message object
  byChannel: Record<string, string[]>; // channelId -> [messageIds]
  status: Record<string, HistoryStatus>; // channelId -> history status
  /**
   * channelId -> cursor for the page before the oldest message held. `null`
   * means the start of the channel is held; absent means history was never
   * fetched, so whether anything older exists is unknown.
   */
  older: Record<string, string | null>;
  olderStatus: Record<string, OlderStatus>;

  addMultipleMessages: (channelId: string, msgs: Message[]) => void;
  addMessage: (msg: Message) => void;
  getChannelMessages: (channelId: string) => Message[];
  updateMessage: (messageId: string, changes: Partial<Message>) => void;
  removeMessage: (messageId: string) => void;
  clearChannelMessages: (channelId: string) => void;
  clearAllMessages: () => void;

  /** The newest page: on open, on retry, and on every resync. */
  fetchChannelMessages: (channelId: string) => Promise<void>;
  /** The page before the oldest message held, when scrolling up. */
  fetchOlderMessages: (channelId: string) => Promise<void>;
  /** Whether every message after `iso` in this channel is held, so a count
   * over held messages is a count over the channel. */
  holdsSince: (channelId: string, iso: string) => boolean;
}

const REFETCH_MARGIN_MS = 5000;

// created_at is an ISO string; ties are broken by id so ordering is stable
const sortByCreatedAt = (ids: string[], messages: Record<string, Message>) =>
  [...ids].sort((a, b) => {
    const diff =
      Date.parse(messages[a].created_at) - Date.parse(messages[b].created_at);
    return diff !== 0 ? diff : messages[a].id.localeCompare(messages[b].id);
  });

export const useMessageStore = create<MessageStore>((set, get) => ({
  messages: {},
  byChannel: {},
  status: {},
  older: {},
  olderStatus: {},

  addMultipleMessages: (channelId, msgs) =>
    set((state) => {
      const newMessages = { ...state.messages };
      const newByChannel = { ...state.byChannel };

      msgs.forEach((m) => {
        newMessages[m.id] = m;
      });

      const existingIds = newByChannel[channelId] ?? [];
      const mergedIds = [
        ...new Set([...existingIds, ...msgs.map((m) => m.id)]),
      ];

      newByChannel[channelId] = sortByCreatedAt(mergedIds, newMessages);

      return { messages: newMessages, byChannel: newByChannel };
    }),

  addMessage: (msg) =>
    set((state) => {
      // REST hydration and the WS echo can both deliver the same message
      if (state.messages[msg.id]) return state;

      const newMessages = { ...state.messages, [msg.id]: msg };
      const existingIds = state.byChannel[msg.channel_id] ?? [];
      return {
        messages: newMessages,
        byChannel: {
          ...state.byChannel,
          [msg.channel_id]: sortByCreatedAt(
            [...existingIds, msg.id],
            newMessages
          ),
        },
      };
    }),

  getChannelMessages: (channelId) => {
    const state = get();
    const ids = state.byChannel[channelId] ?? [];
    return ids.map((id) => state.messages[id]);
  },

  updateMessage: (messageId, changes) =>
    set((state) => {
      const message = state.messages[messageId];
      if (!message) return state;
      return {
        messages: {
          ...state.messages,
          [messageId]: { ...message, ...changes },
        },
      };
    }),

  removeMessage: (messageId) =>
    set((state) => {
      const newMessages = { ...state.messages };
      const msg = newMessages[messageId];
      if (!msg) return state;

      delete newMessages[messageId];

      const newByChannel = { ...state.byChannel };
      newByChannel[msg.channel_id] = (
        newByChannel[msg.channel_id] ?? []
      ).filter((id) => id !== messageId);

      return { messages: newMessages, byChannel: newByChannel };
    }),

  clearChannelMessages: (channelId) => {
    set((state) => {
      const newByChannel = { ...state.byChannel };
      const idsToDelete = newByChannel[channelId] ?? [];
      const newMessages = { ...state.messages };

      idsToDelete.forEach((id) => {
        delete newMessages[id];
      });

      delete newByChannel[channelId];
      const newOlder = { ...state.older };
      delete newOlder[channelId];
      return { messages: newMessages, byChannel: newByChannel, older: newOlder };
    });
  },

  clearAllMessages: () =>
    set({ messages: {}, byChannel: {}, status: {}, older: {}, olderStatus: {} }),

  fetchChannelMessages: async (channel_id: string) => {
    const setStatus = (value: HistoryStatus) =>
      set((state) => ({ status: { ...state.status, [channel_id]: value } }));
    const loadedBefore = get().status[channel_id] === "ready";
    if (!loadedBefore) setStatus("loading");

    let page;
    try {
      page = await getMessagePage(channel_id);
    } catch (error) {
      console.error("Failed to fetch channel messages", error);
      if (!loadedBefore) setStatus("error");
      return;
    }
    const fresh = page.messages;
    const held = get().getChannelMessages(channel_id);
    const oldestFresh = fresh[0];
    const newestHeld = held[held.length - 1];

    // The newest page does not reach back to anything held, and there is more
    // before it: whatever lies between is unknown (a long time offline, or 50
    // messages while the socket was down). Showing the old rows above the new
    // page would present a hole as a continuous conversation, so start again
    // from this page and let scrolling up fill in the rest.
    const gap =
      page.next_cursor !== null &&
      !!oldestFresh &&
      !!newestHeld &&
      Date.parse(newestHeld.created_at) < Date.parse(oldestFresh.created_at);

    if (gap) {
      get().clearChannelMessages(channel_id);
    } else if (fresh.length > 0) {
      // Within the span this page covers, a held message it does not contain
      // was deleted, most likely while the socket was down. The span starts
      // strictly after the page's oldest row (a row stamped the same instant may
      // sit on the page before) or at the start of the channel when this page
      // reaches it. It ends a margin short of the newest row, because a live
      // message landing as this was answered is absent for an innocent reason
      // and is stamped at ingest where a row is stamped at insert. A deletion in
      // the margin has its own event, or the next fetch.
      const from =
        page.next_cursor === null ? -Infinity : Date.parse(oldestFresh.created_at);
      const cutoff =
        Date.parse(fresh[fresh.length - 1].created_at) - REFETCH_MARGIN_MS;
      const present = new Set(fresh.map((m) => m.id));
      held
        .filter((m) => {
          const at = Date.parse(m.created_at);
          return !present.has(m.id) && at > from && at < cutoff;
        })
        .forEach((m) => get().removeMessage(m.id));
    } else if (page.next_cursor === null) {
      // An empty channel: everything held before the margin is gone
      const cutoff = Date.now() - REFETCH_MARGIN_MS;
      held
        .filter((m) => Date.parse(m.created_at) < cutoff)
        .forEach((m) => get().removeMessage(m.id));
    }

    get().addMultipleMessages(channel_id, fresh);
    set((state) => {
      // Overlapping a span already held, the cursor for what is older than that
      // span is still right; only a fresh start, or a first load, takes this
      // page's.
      const keep = !gap && channel_id in state.older;
      return keep ? {} : { older: { ...state.older, [channel_id]: page.next_cursor } };
    });
    setStatus("ready");
  },

  fetchOlderMessages: async (channel_id: string) => {
    const cursor = get().older[channel_id];
    if (!cursor || get().olderStatus[channel_id] === "loading") return;
    const setOlderStatus = (value: OlderStatus) =>
      set((state) => ({
        olderStatus: { ...state.olderStatus, [channel_id]: value },
      }));

    setOlderStatus("loading");
    let page;
    try {
      page = await getMessagePage(channel_id, cursor);
    } catch (error) {
      console.error("Failed to fetch older messages", error);
      setOlderStatus("error");
      return;
    }
    // A refetch that found a gap started this channel over while the request
    // was out. This page belongs to the history that was thrown away.
    if (get().older[channel_id] !== cursor) {
      setOlderStatus("idle");
      return;
    }
    get().addMultipleMessages(channel_id, page.messages);
    set((state) => ({
      older: { ...state.older, [channel_id]: page.next_cursor },
      olderStatus: { ...state.olderStatus, [channel_id]: "idle" },
    }));
  },

  holdsSince: (channelId, iso) => {
    const state = get();
    if (state.older[channelId] === null) return true;
    const oldestId = state.byChannel[channelId]?.[0];
    const oldest = oldestId ? state.messages[oldestId] : undefined;
    return !!oldest && Date.parse(oldest.created_at) <= Date.parse(iso);
  },
}));

eventBus.on(EventType.MESSAGE, (event: EventPayload) => {
  // The gateway rewrites a message's metadata to carry exactly the attachments
  // it claimed, as the same objects the history endpoint returns.
  const metadata = event.metadata as { attachments?: Attachment[] } | undefined;
  useMessageStore.getState().addMessage({
    id: event.event_id,
    content: event.text,
    sender_id: event.sender_id,
    channel_id: eventTargetId(event),
    created_at: event.timestamp,
    attachments: metadata?.attachments ?? [],
  });
});

eventBus.on(EventType.MESSAGE_UPDATE, (event: EventPayload) => {
  const metadata = event.metadata as
    | { action?: string; message_id?: string; edited_at?: string }
    | undefined;
  if (!metadata?.message_id) return;

  if (metadata.action === EventAction.MESSAGE_DELETED) {
    useMessageStore.getState().removeMessage(metadata.message_id);
  } else if (metadata.action === EventAction.MESSAGE_EDITED) {
    useMessageStore.getState().updateMessage(metadata.message_id, {
      content: event.text,
      edited_at: metadata.edited_at,
    });
  }
});

/**
 * Refetch every channel this session has actually opened. `byChannel` is the
 * right scope: it is exactly the set the user can currently see stale, and it
 * does not grow with the size of the account.
 */
onResync(() => {
  // Plus any whose first load failed: they have no rows yet, and are exactly
  // the ones showing an error.
  const { byChannel, status } = useMessageStore.getState();
  const channelIds = [
    ...new Set([
      ...Object.keys(byChannel),
      ...Object.keys(status).filter((id) => status[id] === "error"),
    ]),
  ];
  channelIds.forEach((channelId) => {
    void useMessageStore.getState().fetchChannelMessages(channelId);
  });
});
