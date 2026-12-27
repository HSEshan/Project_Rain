import { create } from "zustand";
import type { Attachment, Message } from "./types";
import {
  getChanges,
  getMessagePage,
  type ChangeFeed,
} from "./messageApiClient";
import { eventBus } from "../utils/EventBus";
import type { ResumeFeeds } from "./resume";
import {
  EventAction,
  EventType,
  type EventPayload,
} from "../utils/eventType";

// Live messages have no edit or deletion timestamp until history is loaded.
type Timestamps = "edited_at" | "deleted_at";
export type StoredMessage = Omit<Message, Timestamps> & Partial<Pick<Message, Timestamps>>;

/**
 * Whether a channel's history has been read. `ready` means the server answered
 * at least once; after that a failed refetch keeps what is on screen rather
 * than turning a conversation into an error.
 */
export type HistoryStatus = "loading" | "ready" | "error";

/** Loading the page before the oldest one held. Separate from `status`: a
 * failed older page must not turn a conversation on screen into an error. */
export type OlderStatus = "idle" | "loading" | "error";

/**
 * How this store stays correct, in one place.
 *
 * Every change in a channel has a number from one counter: a new message its
 * `seq`, every edit and delete the next `change_seq`. `cursor[channel]` is the
 * highest number up to which this tab is known to reflect every change. Each
 * live event carries its number, so:
 *
 * - at or below the cursor, it is a copy of something already applied: drop it
 * - exactly one above, it is the next change: apply it, move the cursor
 * - further above, something in between was missed: apply it, and ask the
 *   server for everything after the cursor (`catchUp`)
 *
 * Applying is idempotent per message as well: a copy of a message older than
 * the one held (a lower `change_seq`) is ignored, and a deleted message is not
 * brought back by a late copy of its creation. So applying a change twice, or
 * out of order, cannot make the screen wrong, which is what lets the server
 * deliver a change more than once (Phase 26 Stage B onwards).
 *
 * A reconnect catches up the same way (`resumeChannels`), from the gateway's
 * answer instead of a request per channel.
 */
interface MessageStore {
  messages: Record<string, StoredMessage>; // messageId -> Message object
  byChannel: Record<string, string[]>; // channelId -> [messageIds], by seq
  status: Record<string, HistoryStatus>; // channelId -> history status
  /**
   * channelId -> cursor for the page before the oldest message held. `null`
   * means the start of the channel is held; absent means history was never
   * fetched, so whether anything older exists is unknown.
   */
  older: Record<string, string | null>;
  olderStatus: Record<string, OlderStatus>;
  /** channelId -> every change up to this number is reflected. Absent until
   * the channel's newest page has loaded; live events are ignored until then,
   * because that page will include them. */
  cursor: Record<string, number>;

  getChannelMessages: (channelId: string) => StoredMessage[];
  /** Apply what the server says this message now is. Ignored if older than
   * the copy held. A tombstone removes it. */
  applyMessage: (msg: StoredMessage) => void;
  /** Apply part of a change to a held message, such as an edit's new text.
   * Ignored if the message is not held or the change is older. */
  updateMessage: (messageId: string, changes: Edit) => void;
  removeMessage: (messageId: string) => void;
  clearChannelMessages: (channelId: string) => void;
  clearAllMessages: () => void;

  /** Bring a channel up to date: its newest page the first time, the changes
   * since the cursor after that. On open and on retry. */
  fetchChannelMessages: (channelId: string) => Promise<void>;
  /** The page before the oldest message held, when scrolling up. */
  fetchOlderMessages: (channelId: string) => Promise<void>;
  /** Whether every message numbered after `seq` in this channel is held, so
   * a count over held messages is a count over the channel. */
  holdsAfter: (channelId: string, seq: number) => boolean;
  /** A live change numbered `changeSeq`: `apply` runs unless it is a copy of
   * something already applied, and a gap behind it starts a catch-up. */
  receiveChange: (channelId: string, changeSeq: number, apply: () => void) => void;
}

const bySeq = (ids: string[], messages: Record<string, StoredMessage>) =>
  [...ids].sort((a, b) => messages[a].seq - messages[b].seq);

/**
 * Not React state: nothing renders from these.
 *
 * `deleted` remembers messages deleted in this session, so a late copy of a
 * message's creation cannot bring it back. `seen` is the highest number any
 * live event has carried per channel, including events that arrived before
 * the channel's cursor existed or while a catch-up was out; after either, a
 * `seen` past the cursor means there is more to fetch.
 */
const deleted = new Set<string>();
const seen = new Map<string, number>();
const catchingUp = new Map<string, Promise<void>>();
/** The latest reconnect waiting for a catch-up (`behind`) to finish. Only the
 * latest: its answer covers every gap before it. */
const waiting = new Map<
  string,
  { behind: Promise<void>; from: number; feed: Promise<ChangeFeed | undefined> }
>();
/** First loads in flight, so two views opening one channel share a request. */
const loading = new Map<string, Promise<void>>();

/** Counts sign-outs, so an answer meant for the previous account is dropped. */
let account = 0;

type Edit = Partial<Message> & { change_seq: number };
const olderEdits = new Map<string, Map<string, Edit>>();

function rememberEdit(channelId: string, id: string, edit: Edit) {
  const edits = olderEdits.get(channelId);
  if (edits && (edits.get(id)?.change_seq ?? -1) < edit.change_seq) {
    edits.set(id, edit);
  }
}

/** A catch-up that keeps finding more stops after this many rounds; the next
 * event or reconnect picks it up. Only reachable while a channel is very
 * busy, since each round reads up to the server's newest number. */
const MAX_CATCH_UP_ROUNDS = 3;

/** Set by the store, for `resumeChannels`. */
let catchUp: (
  channelId: string,
  resumed?: Promise<ChangeFeed | undefined>
) => Promise<void>;

const note = (channelId: string, changeSeq: number) =>
  seen.set(channelId, Math.max(seen.get(channelId) ?? 0, changeSeq));

export const useMessageStore = create<MessageStore>((set, get) => {
  const setStatus = (channelId: string, value: HistoryStatus) =>
    set((state) => ({ status: { ...state.status, [channelId]: value } }));

  const advance = (channelId: string, to: number) =>
    set((state) =>
      (state.cursor[channelId] ?? -1) >= to
        ? {}
        : { cursor: { ...state.cursor, [channelId]: to } }
    );

  /** Add the rows of a history page, keeping any held copy that is newer. */
  const addPage = (channelId: string, rows: Message[]) =>
    set((state) => {
      const messages = { ...state.messages };
      const ids = new Set(state.byChannel[channelId] ?? []);
      for (const row of rows) {
        if (deleted.has(row.id)) continue;
        const held = messages[row.id];
        if (!held || held.change_seq < row.change_seq) messages[row.id] = row;
        ids.add(row.id);
      }
      return {
        messages,
        byChannel: { ...state.byChannel, [channelId]: bySeq([...ids], messages) },
      };
    });

  /**
   * Start the channel over from its newest page. Used the first time, and
   * when catching up is impossible (`reload`) or more than one page of
   * changes away: whatever was held is replaced, never merged across a hole.
   */
  const loadNewest = async (channelId: string, session: number) => {
    const page = await getMessagePage(channelId);
    if (session !== account) return;
    get().clearChannelMessages(channelId);
    addPage(channelId, page.messages);
    set((state) => ({
      older: { ...state.older, [channelId]: page.next_cursor },
      cursor: { ...state.cursor, [channelId]: page.head },
    }));
  };

  /** Everything after the cursor, applied, until the cursor reaches what live
   * events have shown exists. One at a time per channel. `resumed` is the
   * gateway's answer to a reconnect, used for the first round if it has one;
   * live events meanwhile join this catch-up instead of starting another. */
  catchUp = (
    channelId: string,
    resumed?: Promise<ChangeFeed | undefined>
  ): Promise<void> => {
    const running = catchingUp.get(channelId);
    if (running) return running;
    // Without a cursor the run below would end before it is in the map, and
    // then stay there for good
    if (get().cursor[channelId] === undefined) return Promise.resolve();

    const session = account;
    const run = (async () => {
      try {
        for (let round = 0; round < MAX_CATCH_UP_ROUNDS; round++) {
          const after = get().cursor[channelId];
          if (after === undefined) return;
          const answer = round === 0 ? await resumed : undefined;
          // Signed out while waiting for the gateway
          if (session !== account || get().cursor[channelId] === undefined) return;
          const feed = answer ?? (await getChanges(channelId, after));
          // The channel was started over while this was out
          if (session !== account || get().cursor[channelId] === undefined) return;
          if (feed.reload || feed.has_more) {
            await loadNewest(channelId, session);
            if (session !== account) return;
          } else {
            for (const row of feed.changes) {
              // Not held and created at or before the cursor: older than the
              // history held, or deleted. Either way not this tab's to show.
              const held = get().messages[row.id];
              if (!held && row.seq <= after && !row.deleted_at) {
                rememberEdit(channelId, row.id, row);
                continue;
              }
              get().applyMessage(row);
            }
            advance(channelId, feed.cursor);
          }
          if ((seen.get(channelId) ?? 0) <= (get().cursor[channelId] ?? 0)) return;
        }
      } catch (error) {
        // The cursor did not move, so the next event or reconnect tries again
        console.error("Failed to catch up a channel", error);
      } finally {
        if (session === account) catchingUp.delete(channelId);
      }
    })();
    catchingUp.set(channelId, run);
    return run;
  };

  /**
   * One live change, numbered `changeSeq`. `apply` is called unless it is a
   * copy of something already applied.
   */
  const receive = (channelId: string, changeSeq: number, apply: () => void) => {
    note(channelId, changeSeq);
    const cursor = get().cursor[channelId];
    // Not loaded yet: the newest page will include this. A load in flight
    // read its head before this change, possibly, and `fetchChannelMessages`
    // checks `seen` against the head when it lands.
    if (cursor === undefined || changeSeq <= cursor) return;
    apply();
    if (changeSeq === cursor + 1) {
      advance(channelId, changeSeq);
      // A catch-up that has not yet answered may already be behind this; it
      // checks `seen` when it does.
    } else {
      void catchUp(channelId);
    }
  };

  const firstLoad = async (channelId: string, session: number) => {
    const loadedBefore = get().status[channelId] === "ready";
    if (!loadedBefore) setStatus(channelId, "loading");
    try {
      await loadNewest(channelId, session);
      if (session !== account) return;
    } catch (error) {
      if (session !== account) return;
      console.error("Failed to fetch channel messages", error);
      if (!loadedBefore) setStatus(channelId, "error");
      return;
    }
    setStatus(channelId, "ready");
    // Live events that arrived while the page was out were ignored, and the
    // page may have been read before them
    if ((seen.get(channelId) ?? 0) > (get().cursor[channelId] ?? 0)) {
      void catchUp(channelId);
    }
  };

  return {
    messages: {},
    byChannel: {},
    status: {},
    older: {},
    olderStatus: {},
    cursor: {},

    getChannelMessages: (channelId) => {
      const state = get();
      const ids = state.byChannel[channelId] ?? [];
      return ids.map((id) => state.messages[id]);
    },

    applyMessage: (msg) => {
      if (msg.deleted_at) {
        get().removeMessage(msg.id);
        return;
      }
      if (deleted.has(msg.id)) return;
      set((state) => {
        const held = state.messages[msg.id];
        if (held && held.change_seq >= msg.change_seq) return {};
        const messages = { ...state.messages, [msg.id]: msg };
        if (held) return { messages };
        const ids = state.byChannel[msg.channel_id] ?? [];
        return {
          messages,
          byChannel: {
            ...state.byChannel,
            [msg.channel_id]: bySeq([...ids, msg.id], messages),
          },
        };
      });
    },

    updateMessage: (messageId, changes) =>
      set((state) => {
        const message = state.messages[messageId];
        if (!message || message.change_seq >= changes.change_seq) return {};
        return {
          messages: { ...state.messages, [messageId]: { ...message, ...changes } },
        };
      }),

    removeMessage: (messageId) => {
      deleted.add(messageId);
      set((state) => {
        const msg = state.messages[messageId];
        if (!msg) return {};
        const messages = { ...state.messages };
        delete messages[messageId];
        return {
          messages,
          byChannel: {
            ...state.byChannel,
            [msg.channel_id]: (state.byChannel[msg.channel_id] ?? []).filter(
              (id) => id !== messageId
            ),
          },
        };
      });
    },

    clearChannelMessages: (channelId) =>
      set((state) => {
        const messages = { ...state.messages };
        (state.byChannel[channelId] ?? []).forEach((id) => delete messages[id]);
        const byChannel = { ...state.byChannel };
        delete byChannel[channelId];
        const older = { ...state.older };
        delete older[channelId];
        const cursor = { ...state.cursor };
        delete cursor[channelId];
        return { messages, byChannel, older, cursor };
      }),

    clearAllMessages: () => {
      account++;
      loading.clear();
      catchingUp.clear();
      olderEdits.clear();
      waiting.clear();
      deleted.clear();
      seen.clear();
      set({
        messages: {},
        byChannel: {},
        status: {},
        older: {},
        olderStatus: {},
        cursor: {},
      });
    },

    fetchChannelMessages: (channelId) => {
      if (get().cursor[channelId] !== undefined) return catchUp(channelId);
      const running = loading.get(channelId);
      if (running) return running;
      const session = account;
      const run = firstLoad(channelId, session).finally(() => {
        if (session === account) loading.delete(channelId);
      });
      loading.set(channelId, run);
      return run;
    },

    fetchOlderMessages: async (channelId) => {
      const cursor = get().older[channelId];
      if (!cursor || get().olderStatus[channelId] === "loading") return;
      const setOlderStatus = (value: OlderStatus) =>
        set((state) => ({
          olderStatus: { ...state.olderStatus, [channelId]: value },
        }));

      // Only this page can have read an old copy before an edit arrived.
      const edits = new Map<string, Edit>();
      olderEdits.set(channelId, edits);
      setOlderStatus("loading");
      let page;
      try {
        page = await getMessagePage(channelId, cursor);
        if (olderEdits.get(channelId) !== edits) return;
      } catch (error) {
        if (olderEdits.get(channelId) !== edits) return;
        console.error("Failed to fetch older messages", error);
        setOlderStatus("error");
        return;
      } finally {
        if (olderEdits.get(channelId) === edits) olderEdits.delete(channelId);
      }
      // The channel was started over while the request was out. This page
      // belongs to the history that was thrown away.
      if (get().older[channelId] !== cursor) {
        setOlderStatus("idle");
        return;
      }
      addPage(channelId, page.messages.map((row) => {
        const edit = edits.get(row.id);
        return edit && edit.change_seq > row.change_seq ? { ...row, ...edit } : row;
      }));
      set((state) => ({
        older: { ...state.older, [channelId]: page.next_cursor },
        olderStatus: { ...state.olderStatus, [channelId]: "idle" },
      }));
    },

    receiveChange: receive,

    holdsAfter: (channelId, seq) => {
      const state = get();
      if (state.older[channelId] === null) return true;
      // Pages are contiguous, so holding the message right after `seq`, or one
      // before it, means holding everything since. A gap of deleted messages
      // just past `seq` answers no, which only costs a refetch.
      const oldestId = state.byChannel[channelId]?.[0];
      const oldest = oldestId ? state.messages[oldestId] : undefined;
      return !!oldest && oldest.seq <= seq + 1;
    },
  };
});

eventBus.on(EventType.MESSAGE, (event: EventPayload) => {
  // The gateway rewrites a message's metadata to carry exactly the attachments
  // it claimed, as the same objects the history endpoint returns, and the
  // numbers the message took.
  const metadata = event.metadata as
    | { attachments?: Attachment[]; seq?: number; change_seq?: number }
    | undefined;
  const channelId = event.target_id;
  const { seq, change_seq } = metadata ?? {};
  const store = useMessageStore.getState();
  if (typeof seq !== "number" || typeof change_seq !== "number") {
    // Unnumbered means a gateway from before Phase 26 A3; ask the server
    void store.fetchChannelMessages(channelId);
    return;
  }
  store.receiveChange(channelId, change_seq, () =>
    store.applyMessage({
      id: event.event_id,
      content: event.text,
      sender_id: event.sender_id,
      channel_id: channelId,
      created_at: event.timestamp,
      seq,
      change_seq,
      attachments: metadata?.attachments ?? [],
    })
  );
});

eventBus.on(EventType.MESSAGE_UPDATE, (event: EventPayload) => {
  const metadata = event.metadata as
    | {
        action?: string;
        message_id?: string;
        edited_at?: string;
        change_seq?: number;
      }
    | undefined;
  const messageId = metadata?.message_id;
  const changeSeq = metadata?.change_seq;
  if (!messageId) return;
  const channelId = event.target_id;
  const store = useMessageStore.getState();
  if (typeof changeSeq !== "number") {
    void store.fetchChannelMessages(channelId);
    return;
  }

  if (metadata.action === EventAction.MESSAGE_DELETED) {
    store.receiveChange(channelId, changeSeq, () => store.removeMessage(messageId));
  } else if (metadata.action === EventAction.MESSAGE_EDITED) {
    store.receiveChange(channelId, changeSeq, () => {
      const edit = {
        content: event.text,
        edited_at: metadata.edited_at,
        change_seq: changeSeq,
      };
      if (store.messages[messageId]) store.updateMessage(messageId, edit);
      else rememberEdit(channelId, messageId, edit);
    });
  }
});

/**
 * After a reconnect, bring every channel this session has opened up to date.
 * `cursor` is the right scope: it is exactly the set the user can currently see
 * stale, and it does not grow with the size of the account. `ask` sends those
 * cursors to the gateway; a channel it leaves out catches up over REST.
 */
export function resumeChannels(
  ask: (cursors: Record<string, number>) => Promise<ResumeFeeds>
): void {
  const { cursor, status } = useMessageStore.getState();
  const session = account;
  const answer = ask(cursor);
  Object.keys(cursor).forEach((channelId) => {
    const feed = answer.then((feeds) => feeds[channelId]);
    // After any catch-up still out: it may have been read before the gap ended
    const running = catchingUp.get(channelId);
    if (!running) {
      void catchUp(channelId, feed);
      return;
    }
    // Begun before the drop, so it may have been read before the gap ended. If
    // it moves the cursor, the gateway's answer is no longer for this one.
    const queued = waiting.get(channelId)?.behind === running;
    waiting.set(channelId, { behind: running, from: cursor[channelId], feed });
    if (queued) return;
    void running.then(() => {
      const next = waiting.get(channelId);
      if (next?.behind !== running) return; // signed out since
      waiting.delete(channelId);
      const moved =
        useMessageStore.getState().cursor[channelId] !== next.from;
      return catchUp(channelId, moved ? undefined : next.feed);
    });
  });
  // First pages still out were asked for before the gap ended too
  loading.forEach((page, channelId) => {
    void page.then(() => {
      if (session !== account) return;
      return useMessageStore.getState().fetchChannelMessages(channelId);
    });
  });
  // Those whose first load failed have no cursor yet, and show an error
  Object.keys(status)
    .filter((id) => status[id] === "error" && cursor[id] === undefined)
    .forEach((id) => void useMessageStore.getState().fetchChannelMessages(id));
}
