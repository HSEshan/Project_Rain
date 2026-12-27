import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Message } from "./types";
import type { ChangeFeed, MessagePage } from "./messageApiClient";
import { eventBus } from "../utils/EventBus";
import { EventAction, EventType, TargetType } from "../utils/eventType";
import type { ResumeFeeds } from "./resume";

// The store talks to the server through these two functions; every test
// decides what the server answers.
const getMessagePage = vi.fn<(channelId: string, before?: string) => Promise<MessagePage>>();
const getChanges = vi.fn<(channelId: string, after: number) => Promise<ChangeFeed>>();
vi.mock("./messageApiClient", () => ({
  getMessagePage: (channelId: string, before?: string) => getMessagePage(channelId, before),
  getChanges: (channelId: string, after: number) => getChanges(channelId, after),
}));

const { resumeChannels, useMessageStore } = await import("./messageStore");

const CHANNEL = "c1";
const T0 = Date.parse("2026-01-01T00:00:00Z");

/** Message `n`: number n, stamped n minutes after T0, never edited. */
function msg(n: number, changes: Partial<Message> = {}): Message {
  return {
    id: `m${n}`,
    content: `m${n}`,
    sender_id: "u1",
    channel_id: CHANNEL,
    created_at: new Date(T0 + n * 60_000).toISOString(),
    seq: n,
    change_seq: n,
    attachments: [],
    edited_at: null,
    deleted_at: null,
    ...changes,
  };
}

const page = (ns: number[], next_cursor: string | null, head?: number): MessagePage => ({
  messages: ns.map((n) => msg(n)),
  next_cursor,
  head: head ?? Math.max(0, ...ns),
});

const feed = (changes: Message[], cursor: number, extra: Partial<ChangeFeed> = {}): ChangeFeed => ({
  changes,
  cursor,
  has_more: false,
  reload: false,
  ...extra,
});

const held = () =>
  useMessageStore
    .getState()
    .getChannelMessages(CHANNEL)
    .map((m) => m.content);
const cursor = () => useMessageStore.getState().cursor[CHANNEL];

/** What the gateway delivers for a new message. */
function created(n: number) {
  eventBus.emit({
    event_id: `m${n}`,
    event_type: EventType.MESSAGE,
    sender_id: "u1",
    target_type: TargetType.CHANNEL,
    target_id: CHANNEL,
    text: `m${n}`,
    metadata: { seq: n, change_seq: n, attachments: [] },
    timestamp: new Date(T0 + n * 60_000).toISOString(),
  });
}

/** What rest_api publishes for an edit or a delete. */
function changed(n: number, changeSeq: number, text: string | null) {
  eventBus.emit({
    event_id: `e${changeSeq}`,
    event_type: EventType.MESSAGE_UPDATE,
    sender_id: "u1",
    target_type: TargetType.CHANNEL,
    target_id: CHANNEL,
    text: text ?? "",
    metadata: {
      action: text === null ? EventAction.MESSAGE_DELETED : EventAction.MESSAGE_EDITED,
      message_id: `m${n}`,
      seq: n,
      change_seq: changeSeq,
      edited_at: "2026-01-02T00:00:00Z",
    },
    timestamp: "2026-01-02T00:00:00Z",
  });
}

/** Let promises started by an event handler settle. */
const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

async function open(ns: number[], next_cursor: string | null = null, head?: number) {
  getMessagePage.mockResolvedValueOnce(page(ns, next_cursor, head));
  await useMessageStore.getState().fetchChannelMessages(CHANNEL);
}

beforeEach(() => {
  useMessageStore.getState().clearAllMessages();
  getMessagePage.mockReset();
  getChanges.mockReset();
});

describe("history pages", () => {
  it("loads the newest page, then older pages until the start", async () => {
    const store = useMessageStore.getState();
    await open([3, 4], "before-3");
    expect(held()).toEqual(["m3", "m4"]);
    expect(useMessageStore.getState().older[CHANNEL]).toBe("before-3");
    expect(cursor()).toBe(4);

    getMessagePage.mockResolvedValueOnce(page([1, 2], null));
    await store.fetchOlderMessages(CHANNEL);
    expect(getMessagePage).toHaveBeenLastCalledWith(CHANNEL, "before-3");
    expect(held()).toEqual(["m1", "m2", "m3", "m4"]);
    expect(useMessageStore.getState().older[CHANNEL]).toBeNull();

    // At the start there is nothing to ask for
    await store.fetchOlderMessages(CHANNEL);
    expect(getMessagePage).toHaveBeenCalledTimes(2);
  });

  it("follows the page's head, not its newest message", async () => {
    // Change 6 was an edit to a message older than this page
    await open([3, 4], "before-3", 6);
    expect(cursor()).toBe(6);
    created(7);
    expect(held()).toEqual(["m3", "m4", "m7"]);
    expect(getChanges).not.toHaveBeenCalled();
  });

  it("knows whether it holds everything after a point", async () => {
    const store = useMessageStore.getState();
    await open([3, 4], "before-3");
    expect(store.holdsAfter(CHANNEL, 3)).toBe(true);
    expect(store.holdsAfter(CHANNEL, 2)).toBe(true);
    expect(store.holdsAfter(CHANNEL, 1)).toBe(false);

    getMessagePage.mockResolvedValueOnce(page([1, 2], null));
    await store.fetchOlderMessages(CHANNEL);
    expect(store.holdsAfter(CHANNEL, 0)).toBe(true);
  });
});

describe("live changes by number", () => {
  it("applies the next change and drops copies of applied ones", async () => {
    await open([1, 2]);
    created(3);
    changed(1, 4, "m1 edited");
    expect(held()).toEqual(["m1 edited", "m2", "m3"]);
    expect(cursor()).toBe(4);

    // Delivered again: nothing changes, nothing is fetched
    created(3);
    changed(1, 4, "m1 edited");
    expect(held()).toEqual(["m1 edited", "m2", "m3"]);
    changed(2, 5, null);
    expect(held()).toEqual(["m1 edited", "m3"]);
    expect(cursor()).toBe(5);
    expect(getChanges).not.toHaveBeenCalled();
  });

  it("catches up from the cursor when a change is missing", async () => {
    await open([1, 2, 3]);
    // 4 created m4, 5 edited m1, 6 deleted m2: this tab saw none of them
    getChanges.mockResolvedValueOnce(
      feed(
        [
          msg(4),
          msg(1, { content: "m1 edited", change_seq: 5 }),
          msg(2, { content: "", change_seq: 6, deleted_at: "2026-01-02T00:00:00Z" }),
          msg(7),
        ],
        7
      )
    );
    created(7);
    // Shown at once, before the catch-up answers
    expect(held()).toEqual(["m1", "m2", "m3", "m7"]);
    expect(cursor()).toBe(3);

    await settle();
    expect(getChanges).toHaveBeenCalledWith(CHANNEL, 3);
    expect(held()).toEqual(["m1 edited", "m3", "m4", "m7"]);
    expect(cursor()).toBe(7);
  });

  it("moves on from your own edit and delete without a catch-up", async () => {
    // Review L5 said the actor never gets these events. It does: they are
    // channel-addressed, and the gateway delivers them to every member,
    // the actor included. The editing tab applies the response first, and
    // the event that follows is still what moves its cursor.
    await open([1, 2]);
    const store = useMessageStore.getState();
    store.updateMessage("m1", { content: "mine, edited", change_seq: 3 });
    changed(1, 3, "mine, edited");
    expect(cursor()).toBe(3);
    store.removeMessage("m2");
    changed(2, 4, null);
    expect(cursor()).toBe(4);
    created(5);
    expect(cursor()).toBe(5);
    expect(held()).toEqual(["mine, edited", "m5"]);
    expect(getChanges).not.toHaveBeenCalled();
  });

  it("does not let a stale copy undo a newer change", async () => {
    await open([1, 2]);
    changed(1, 3, "newer");
    // An older copy of m1 (change 1) arrives on a page fetched earlier
    useMessageStore.getState().applyMessage(msg(1));
    expect(held()).toEqual(["newer", "m2"]);
  });

  it("does not bring back a deleted message from a late copy", async () => {
    await open([1, 2]);
    getChanges.mockResolvedValueOnce(feed([], 4));
    changed(2, 4, null); // the delete arrives before change 3
    expect(held()).toEqual(["m1"]);
    useMessageStore.getState().applyMessage(msg(2));
    expect(held()).toEqual(["m1"]);
  });

  it("ignores a channel it has not loaded, then catches up after loading", async () => {
    created(5); // before the channel was ever opened
    expect(held()).toEqual([]);

    // The page was read before change 5 committed
    getChanges.mockResolvedValueOnce(feed([msg(5)], 5));
    await open([3, 4]);
    await settle();
    expect(getChanges).toHaveBeenCalledWith(CHANNEL, 4);
    expect(held()).toEqual(["m3", "m4", "m5"]);
  });

  it("does not show an edited message older than what it holds", async () => {
    await open([10, 11], "before-10");
    // m2 was edited (change 12) and m12 created (13); m2 is not held
    getChanges.mockResolvedValueOnce(
      feed([msg(2, { content: "old, edited", change_seq: 12 }), msg(13)], 13)
    );
    created(13);
    await settle();
    expect(held()).toEqual(["m10", "m11", "m13"]);
  });
});

describe("starting over", () => {
  it("starts over when the server says the cursor cannot be caught up", async () => {
    await open([1, 2]);
    getChanges.mockResolvedValueOnce(feed([], 90, { reload: true }));
    getMessagePage.mockResolvedValueOnce(page([80, 81], "before-80", 90));
    await useMessageStore.getState().fetchChannelMessages(CHANNEL);
    expect(held()).toEqual(["m80", "m81"]);
    expect(cursor()).toBe(90);
    expect(useMessageStore.getState().older[CHANNEL]).toBe("before-80");
  });

  it("starts over rather than replaying more than a page of changes", async () => {
    await open([1, 2]);
    getChanges.mockResolvedValueOnce(feed([msg(3)], 3, { has_more: true }));
    getMessagePage.mockResolvedValueOnce(page([500, 501], "before-500"));
    await useMessageStore.getState().fetchChannelMessages(CHANNEL);
    expect(held()).toEqual(["m500", "m501"]);
    expect(cursor()).toBe(501);
  });

  it("discards an older page that a fresh start made obsolete", async () => {
    const store = useMessageStore.getState();
    await open([3, 4], "before-3");

    let answerOlder!: (value: MessagePage) => void;
    getMessagePage.mockReturnValueOnce(new Promise((resolve) => (answerOlder = resolve)));
    const older = store.fetchOlderMessages(CHANNEL);

    getChanges.mockResolvedValueOnce(feed([], 101, { reload: true }));
    getMessagePage.mockResolvedValueOnce(page([100, 101], "before-100"));
    await store.fetchChannelMessages(CHANNEL);
    answerOlder(page([1, 2], null));
    await older;

    expect(held()).toEqual(["m100", "m101"]);
    expect(useMessageStore.getState().older[CHANNEL]).toBe("before-100");
  });
});

describe("reconnecting", () => {
  /** Reconnect; the result is the gateway's answer, sent when called. */
  function reconnect() {
    let answer!: (feeds: ResumeFeeds) => void;
    const ask = vi.fn<(cursors: Record<string, number>) => Promise<ResumeFeeds>>(
      () => new Promise((resolve) => (answer = resolve))
    );
    resumeChannels(ask);
    return { ask, answer: (feeds: ResumeFeeds) => (answer(feeds), settle()) };
  }

  it("applies the gateway's answer without asking rest_api", async () => {
    await open([1, 2]);
    const { ask, answer } = reconnect();
    expect(ask).toHaveBeenCalledWith({ [CHANNEL]: 2 });
    await answer({ [CHANNEL]: feed([msg(3)], 3) });
    expect(held()).toEqual(["m1", "m2", "m3"]);
    expect(cursor()).toBe(3);
    expect(getChanges).not.toHaveBeenCalled();
    expect(getMessagePage).toHaveBeenCalledTimes(1);
  });

  it("asks rest_api for a channel the gateway left out", async () => {
    await open([1, 2]);
    getChanges.mockResolvedValueOnce(feed([msg(3)], 3));
    await reconnect().answer({});
    expect(getChanges).toHaveBeenCalledWith(CHANNEL, 2);
    expect(held()).toEqual(["m1", "m2", "m3"]);
  });

  it("starts over when too much was missed", async () => {
    await open([1, 2]);
    getMessagePage.mockResolvedValueOnce(page([400, 401], "older"));
    await reconnect().answer({ [CHANNEL]: feed([], 90, { reload: true }) });
    expect(held()).toEqual(["m400", "m401"]);
  });

  it("does not ask rest_api about a gap the answer is about to fill", async () => {
    await open([1, 2]);
    const { answer } = reconnect();
    created(5); // live, before the answer: 3 and 4 are missing
    await answer({ [CHANNEL]: feed([msg(3), msg(4), msg(5)], 5) });
    expect(held()).toEqual(["m1", "m2", "m3", "m4", "m5"]);
    expect(getChanges).not.toHaveBeenCalled();
  });

  it("goes on to fetch what arrived after the answer was read", async () => {
    await open([1, 2]);
    const { answer } = reconnect();
    created(5);
    getChanges.mockResolvedValueOnce(feed([msg(4), msg(5)], 5));
    await answer({ [CHANNEL]: feed([msg(3)], 3) });
    expect(getChanges).toHaveBeenCalledExactlyOnceWith(CHANNEL, 3);
    expect(held()).toEqual(["m1", "m2", "m3", "m4", "m5"]);
  });

  // Its answer may have been read before the connection came back, and the
  // gateway's is for a cursor it has since moved
  it("asks again after a catch-up from before the drop", async () => {
    await open([1, 2]);
    let finish!: (f: ChangeFeed) => void;
    getChanges.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
    void useMessageStore.getState().fetchChannelMessages(CHANNEL);
    const { answer } = reconnect();
    await answer({ [CHANNEL]: feed([], 4, { reload: true }) });
    getChanges.mockResolvedValueOnce(feed([msg(4)], 4));
    finish(feed([msg(3)], 3));
    await settle();
    expect(getChanges).toHaveBeenLastCalledWith(CHANNEL, 3);
    expect(held()).toEqual(["m1", "m2", "m3", "m4"]);
    expect(getMessagePage).toHaveBeenCalledTimes(1);
  });

  it("catches up a channel that was still loading", async () => {
    let finish!: (p: MessagePage) => void;
    getMessagePage.mockReturnValueOnce(
      new Promise((resolve) => (finish = resolve))
    );
    void useMessageStore.getState().fetchChannelMessages(CHANNEL);
    await reconnect().answer({});
    getChanges.mockResolvedValueOnce(feed([msg(3)], 3));
    finish(page([1, 2], null)); // read before 3 was sent to a dead socket
    await settle();
    expect(held()).toEqual(["m1", "m2", "m3"]);
  });

  it("asks for nothing after signing out while it waits", async () => {
    await open([1, 2]);
    const { answer } = reconnect();
    useMessageStore.getState().clearAllMessages();
    await answer({});
    expect(getChanges).not.toHaveBeenCalled();
  });

  it("uses the newest answer when two reconnects wait on one catch-up", async () => {
    await open([1]);
    let finish!: (f: ChangeFeed) => void;
    getChanges.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
    void useMessageStore.getState().fetchChannelMessages(CHANNEL);
    await reconnect().answer({ [CHANNEL]: feed([], 1) });
    await reconnect().answer({ [CHANNEL]: feed([msg(2)], 2) }); // 2 was missed in between
    finish(feed([], 1));
    await settle();
    expect(held()).toEqual(["m1", "m2"]);
    expect(cursor()).toBe(2);
  });

  it("still catches up after signing out with a reconnect waiting", async () => {
    await open([1]);
    let finish!: (f: ChangeFeed) => void;
    getChanges.mockReturnValueOnce(new Promise((resolve) => (finish = resolve)));
    void useMessageStore.getState().fetchChannelMessages(CHANNEL);
    await reconnect().answer({});
    useMessageStore.getState().clearAllMessages();
    finish(feed([], 1));
    await settle();

    await open([1]);
    await reconnect().answer({ [CHANNEL]: feed([msg(2)], 2) });
    expect(held()).toEqual(["m1", "m2"]);
  });

  it("keeps what it holds and its cursor when the catch-up fails", async () => {
    await open([1, 2]);
    getChanges.mockRejectedValueOnce(new Error("offline"));
    vi.spyOn(console, "error").mockImplementationOnce(() => {});
    await useMessageStore.getState().fetchChannelMessages(CHANNEL);
    expect(held()).toEqual(["m1", "m2"]);
    expect(cursor()).toBe(2);
  });
});

describe("opening", () => {
  it("shares one request between two opens of the same channel", async () => {
    getMessagePage.mockResolvedValueOnce(page([1, 2], null));
    const store = useMessageStore.getState();
    await Promise.all([store.fetchChannelMessages(CHANNEL), store.fetchChannelMessages(CHANNEL)]);
    expect(getMessagePage).toHaveBeenCalledTimes(1);
    expect(held()).toEqual(["m1", "m2"]);
  });
});

describe("changes while history is loading", () => {
  /** Reconnect to a gateway that leaves every channel to rest_api. */
  const reconnectUnanswered = () => resumeChannels(() => Promise.resolve({}));

  it("keeps the newest edit made while an older page was out", async () => {
    await open([2], "before-2");
    getMessagePage.mockResolvedValueOnce(page([1], null, 2));
    const pending = useMessageStore.getState().fetchOlderMessages(CHANNEL);
    changed(1, 3, "first");
    changed(1, 4, "edited");
    await pending;
    expect(cursor()).toBe(4);
    expect(held()).toEqual(["edited", "m2"]);
  });

  it("keeps a newer page copy over an edit from catch-up", async () => {
    await open([2], "before-2");
    getChanges.mockResolvedValueOnce(feed([msg(1, { change_seq: 3 })], 3));
    const pending = useMessageStore.getState().fetchChannelMessages(CHANNEL);
    getMessagePage.mockResolvedValueOnce({
      messages: [msg(1, { change_seq: 4, content: "newer" })],
      next_cursor: null,
      head: 4,
    });
    await useMessageStore.getState().fetchOlderMessages(CHANNEL);
    await pending;
    expect(held()).toEqual(["newer", "m2"]);
  });

  it("forgets edits when the older page fails", async () => {
    await open([2], "before-2");
    getMessagePage.mockRejectedValueOnce(new Error("offline"));
    const pending = useMessageStore.getState().fetchOlderMessages(CHANNEL);
    changed(1, 3, "edited");
    await pending;
    expect(useMessageStore.getState().olderStatus[CHANNEL]).toBe("error");
    changed(1, 4, "between requests");
    getMessagePage.mockResolvedValueOnce(page([1], null));
    await useMessageStore.getState().fetchOlderMessages(CHANNEL);
    expect(held()).toEqual(["m1", "m2"]);
  });

  it("recovers a message missed during the first load", async () => {
    getChanges.mockResolvedValueOnce(feed([msg(2)], 2));
    const pending = open([1]);
    reconnectUnanswered();
    await pending;
    await settle();
    expect(held()).toEqual(["m1", "m2"]);
  });

  it("reads again once for repeated reconnects during a catch-up", async () => {
    await open([1]);
    getChanges.mockResolvedValueOnce(feed([], 1)).mockResolvedValueOnce(feed([msg(2)], 2));
    const pending = useMessageStore.getState().fetchChannelMessages(CHANNEL);
    await Promise.resolve(); // its request goes out before the first reconnect
    reconnectUnanswered();
    reconnectUnanswered();
    reconnectUnanswered();
    expect(getChanges).toHaveBeenCalledTimes(1);
    await pending;
    await settle();
    expect(getChanges).toHaveBeenCalledTimes(2);
    expect(held()).toEqual(["m1", "m2"]);
  });

  it("ignores an old account's first page and queued reconnect", async () => {
    const pending = open([1]);
    reconnectUnanswered();
    useMessageStore.getState().clearAllMessages();
    await open([2]);
    await pending;
    expect(held()).toEqual(["m2"]);
    expect(getChanges).not.toHaveBeenCalled();
  });
});
