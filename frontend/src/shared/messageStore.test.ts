import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Message } from "./types";
import type { MessagePage } from "./messageApiClient";

// The store talks to the server through this one function; every test decides
// what the server answers.
const getMessagePage = vi.fn<(channelId: string, before?: string) => Promise<MessagePage>>();
vi.mock("./messageApiClient", () => ({
  getMessagePage: (channelId: string, before?: string) =>
    getMessagePage(channelId, before),
}));

const { useMessageStore } = await import("./messageStore");

const CHANNEL = "c1";
const T0 = Date.parse("2026-01-01T00:00:00Z");

/** Message `n`, stamped `n` minutes after T0, so order follows the number. */
function msg(n: number): Message {
  return {
    id: `m${n}`,
    content: `m${n}`,
    sender_id: "u1",
    channel_id: CHANNEL,
    created_at: new Date(T0 + n * 60_000).toISOString(),
  };
}

const page = (ns: number[], next_cursor: string | null): MessagePage => ({
  messages: ns.map(msg),
  next_cursor,
});

const held = () =>
  useMessageStore
    .getState()
    .getChannelMessages(CHANNEL)
    .map((m) => m.id);

beforeEach(() => {
  useMessageStore.getState().clearAllMessages();
  getMessagePage.mockReset();
});

describe("history pages", () => {
  it("loads the newest page, then older pages until the start", async () => {
    const store = useMessageStore.getState();
    getMessagePage.mockResolvedValueOnce(page([3, 4], "before-3"));
    await store.fetchChannelMessages(CHANNEL);
    expect(held()).toEqual(["m3", "m4"]);
    expect(useMessageStore.getState().older[CHANNEL]).toBe("before-3");

    getMessagePage.mockResolvedValueOnce(page([1, 2], null));
    await store.fetchOlderMessages(CHANNEL);
    expect(getMessagePage).toHaveBeenLastCalledWith(CHANNEL, "before-3");
    expect(held()).toEqual(["m1", "m2", "m3", "m4"]);
    expect(useMessageStore.getState().older[CHANNEL]).toBeNull();

    // At the start there is nothing to ask for
    await store.fetchOlderMessages(CHANNEL);
    expect(getMessagePage).toHaveBeenCalledTimes(2);
  });

  it("keeps the older cursor when a refetch overlaps what is held", async () => {
    const store = useMessageStore.getState();
    getMessagePage.mockResolvedValueOnce(page([3, 4], "before-3"));
    await store.fetchChannelMessages(CHANNEL);
    getMessagePage.mockResolvedValueOnce(page([1, 2], "before-1"));
    await store.fetchOlderMessages(CHANNEL);

    // A resync: the newest page now starts at m4 and has one new message
    getMessagePage.mockResolvedValueOnce(page([4, 5], "before-4"));
    await store.fetchChannelMessages(CHANNEL);
    expect(held()).toEqual(["m1", "m2", "m3", "m4", "m5"]);
    // Still the cursor for what is older than m1, not the new page's
    expect(useMessageStore.getState().older[CHANNEL]).toBe("before-1");
  });

  it("starts over when the newest page does not reach what is held", async () => {
    const store = useMessageStore.getState();
    getMessagePage.mockResolvedValueOnce(page([1, 2], null));
    await store.fetchChannelMessages(CHANNEL);

    // Back after a long time away: m3..m99 are unknown
    getMessagePage.mockResolvedValueOnce(page([100, 101], "before-100"));
    await store.fetchChannelMessages(CHANNEL);
    expect(held()).toEqual(["m100", "m101"]);
    expect(useMessageStore.getState().older[CHANNEL]).toBe("before-100");
  });

  it("drops messages deleted while away, only inside the span the page covers", async () => {
    const store = useMessageStore.getState();
    getMessagePage.mockResolvedValueOnce(page([10, 11, 12, 13], "before-10"));
    await store.fetchChannelMessages(CHANNEL);
    getMessagePage.mockResolvedValueOnce(page([5, 6], null));
    await store.fetchOlderMessages(CHANNEL);

    // m12 was deleted, and this page spans m11 to m20, so its absence means
    // something. m10 and earlier lie before the span: the page says nothing
    // about them, so they are kept.
    getMessagePage.mockResolvedValueOnce(page([11, 13, 20], "before-11"));
    await store.fetchChannelMessages(CHANNEL);
    expect(held()).toEqual(["m5", "m6", "m10", "m11", "m13", "m20"]);
  });

  it("discards an older page that a fresh start made obsolete", async () => {
    const store = useMessageStore.getState();
    getMessagePage.mockResolvedValueOnce(page([3, 4], "before-3"));
    await store.fetchChannelMessages(CHANNEL);

    let answerOlder!: (value: MessagePage) => void;
    getMessagePage.mockReturnValueOnce(
      new Promise((resolve) => (answerOlder = resolve))
    );
    const older = store.fetchOlderMessages(CHANNEL);

    getMessagePage.mockResolvedValueOnce(page([100, 101], "before-100"));
    await store.fetchChannelMessages(CHANNEL);
    answerOlder(page([1, 2], null));
    await older;

    expect(held()).toEqual(["m100", "m101"]);
    expect(useMessageStore.getState().older[CHANNEL]).toBe("before-100");
  });

  it("knows whether it holds everything after a point", async () => {
    const store = useMessageStore.getState();
    getMessagePage.mockResolvedValueOnce(page([3, 4], "before-3"));
    await store.fetchChannelMessages(CHANNEL);
    expect(store.holdsSince(CHANNEL, msg(3).created_at)).toBe(true);
    expect(store.holdsSince(CHANNEL, msg(1).created_at)).toBe(false);

    getMessagePage.mockResolvedValueOnce(page([1, 2], null));
    await store.fetchOlderMessages(CHANNEL);
    expect(store.holdsSince(CHANNEL, "2000-01-01T00:00:00Z")).toBe(true);
  });
});
