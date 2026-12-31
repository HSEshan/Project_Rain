import { beforeEach, describe, expect, it, vi } from "vitest";
import type { Message } from "./types";
import type { MessagePage } from "./messageApiClient";
import type { ReadState } from "./channelApiClient";
import { eventBus } from "../realtime/EventBus";
import { EventAction, EventType, TargetType } from "../realtime/eventType";

const getReadStates = vi.fn<() => Promise<ReadState[]>>();
const markChannelRead = vi.fn<(channelId: string, seq?: number) => Promise<void>>();
vi.mock("./channelApiClient", () => ({
  getReadStates: () => getReadStates(),
  markChannelRead: (channelId: string, seq?: number) => markChannelRead(channelId, seq),
}));
const getMessagePage = vi.fn<(channelId: string) => Promise<MessagePage>>();
vi.mock("./messageApiClient", () => ({
  getMessagePage: (channelId: string) => getMessagePage(channelId),
  getChanges: vi.fn(),
}));

const { getChanges } = await import("./messageApiClient");
const { useReadStore } = await import("./readStore");
const { useMessageStore } = await import("./messageStore");
const { applySnapshot } = await import("./snapshot");

const CHANNEL = "c1";
const SELF = "me";
const OTHER = "them";
const T0 = Date.parse("2026-01-01T00:00:00Z");

const at = (n: number) => new Date(T0 + n * 60_000).toISOString();

function msg(n: number, sender = OTHER): Message {
  return {
    id: `m${n}`,
    content: `m${n}`,
    sender_id: sender,
    channel_id: CHANNEL,
    created_at: at(n),
    seq: n,
    change_seq: n,
    attachments: [],
    edited_at: null,
    deleted_at: null,
  };
}

/** What the gateway delivers for a new message. */
function arrives(n: number, sender = OTHER) {
  eventBus.emit({
    event_id: `m${n}`,
    event_type: EventType.MESSAGE,
    sender_id: sender,
    target_type: TargetType.CHANNEL,
    target_id: CHANNEL,
    text: `m${n}`,
    metadata: { seq: n, change_seq: n, attachments: [] },
    timestamp: at(n),
  });
}

/** Another tab of the same person read the channel. */
function readElsewhere(seq: number) {
  eventBus.emit({
    event_id: `r${seq}`,
    event_type: EventType.NOTIFICATION,
    sender_id: SELF,
    target_type: TargetType.USER,
    target_id: SELF,
    text: "",
    metadata: {
      action: EventAction.READ_STATE_UPDATED,
      channel_id: CHANNEL,
      last_read_seq: seq,
    },
    timestamp: at(seq),
  });
}

async function serverSays(state: Partial<ReadState>) {
  getReadStates.mockResolvedValueOnce([
    {
      channel_id: CHANNEL,
      last_read_seq: 0,
      last_message_seq: 0,
      last_message_at: null,
      unread_count: 0,
      ...state,
    },
  ]);
  await useReadStore.getState().fetchReadStates();
}

const unread = () => useReadStore.getState().reads[CHANNEL]?.unread ?? 0;

beforeEach(() => {
  useReadStore.getState().reset();
  useReadStore.getState().setSelfId(SELF);
  useMessageStore.getState().clearAllMessages();
  getReadStates.mockReset();
  markChannelRead.mockReset().mockResolvedValue(undefined);
  getMessagePage.mockReset();
});

describe("counting unread messages by number", () => {
  it("counts each message once, however often it is delivered", async () => {
    await serverSays({ last_read_seq: 2, last_message_seq: 2 });
    arrives(3);
    arrives(4);
    arrives(3);
    arrives(4);
    expect(unread()).toBe(2);
  });

  it("does not count again what the server already counted", async () => {
    // Message 3 arrived before the fetch and is in its count; a late copy
    // of it must not add a second
    await serverSays({ last_read_seq: 2, last_message_seq: 3, unread_count: 1 });
    arrives(3);
    expect(unread()).toBe(1);
    arrives(4);
    expect(unread()).toBe(2);
  });

  it("never counts your own messages, and sending reads the channel", async () => {
    await serverSays({ last_read_seq: 0, last_message_seq: 1, unread_count: 1 });
    arrives(2, SELF);
    expect(markChannelRead).toHaveBeenCalledWith(CHANNEL, 2);
    expect(unread()).toBe(0);
    expect(useReadStore.getState().reads[CHANNEL].lastReadSeq).toBe(2);
  });

  it("reads what arrives in the channel on screen, by its number", async () => {
    await serverSays({ last_read_seq: 1, last_message_seq: 1 });
    useReadStore.getState().setActiveChannel(CHANNEL);
    arrives(2);
    expect(unread()).toBe(0);
    expect(markChannelRead).toHaveBeenCalledWith(CHANNEL, 2);
  });
});

describe("marking read", () => {
  it("sends the number, and coalesces marks that follow it", async () => {
    vi.useFakeTimers();
    try {
      await serverSays({ last_read_seq: 0, last_message_seq: 3, unread_count: 3 });
      const { markRead } = useReadStore.getState();
      markRead(CHANNEL, 2);
      markRead(CHANNEL, 3);
      markRead(CHANNEL, 1);
      expect(markChannelRead.mock.calls).toEqual([[CHANNEL, 2]]);
      vi.advanceTimersByTime(1500);
      expect(markChannelRead.mock.calls).toEqual([[CHANNEL, 2], [CHANNEL, 3]]);
      expect(useReadStore.getState().reads[CHANNEL].lastReadSeq).toBe(3);
    } finally {
      vi.useRealTimers();
    }
  });

  it("does not ask again for what is already read", async () => {
    await serverSays({ last_read_seq: 5, last_message_seq: 5 });
    useReadStore.getState().markRead(CHANNEL, 4);
    expect(markChannelRead).not.toHaveBeenCalled();
  });
});

describe("a read in another tab", () => {
  it("recounts from the messages held after it", async () => {
    getMessagePage.mockResolvedValueOnce({
      messages: [msg(1), msg(2, SELF), msg(3), msg(4)],
      next_cursor: null,
      head: 4,
    });
    await useMessageStore.getState().fetchChannelMessages(CHANNEL);
    await serverSays({ last_read_seq: 0, last_message_seq: 4, unread_count: 3 });
    readElsewhere(2);
    expect(unread()).toBe(2);
    // An older read is not news
    readElsewhere(1);
    expect(unread()).toBe(2);
  });

  it("asks the server when this tab does not hold enough to count", async () => {
    getMessagePage.mockResolvedValueOnce({
      messages: [msg(8), msg(9)],
      next_cursor: "before-8",
      head: 9,
    });
    await useMessageStore.getState().fetchChannelMessages(CHANNEL);
    await serverSays({ last_read_seq: 0, last_message_seq: 9, unread_count: 9 });
    getReadStates.mockResolvedValueOnce([
      {
        channel_id: CHANNEL,
        last_read_seq: 3,
        last_message_seq: 9,
        last_message_at: at(9),
        unread_count: 6,
      },
    ]);
    readElsewhere(3);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(getReadStates).toHaveBeenCalledTimes(2);
    expect(unread()).toBe(6);
  });
});

/** What the gateway delivers when a message is deleted. */
function deleted(n: number, changeSeq: number, actor = OTHER) {
  eventBus.emit({
    event_id: `d${n}`,
    event_type: EventType.MESSAGE_UPDATE,
    sender_id: actor,
    target_type: TargetType.CHANNEL,
    target_id: CHANNEL,
    text: "",
    metadata: {
      action: EventAction.MESSAGE_DELETED,
      message_id: `m${n}`,
      seq: n,
      change_seq: changeSeq,
    },
    timestamp: at(changeSeq),
  });
}

describe("a deleted message", () => {
  it("keeps a deleted live message out of the badge when reopening", async () => {
    getMessagePage.mockResolvedValueOnce({ messages: [msg(1)], next_cursor: null, head: 1 });
    await useMessageStore.getState().fetchChannelMessages(CHANNEL);
    await serverSays({ last_read_seq: 1, last_message_seq: 1 });
    arrives(2);
    arrives(3);
    deleted(3, 4);
    expect(unread()).toBe(1);
    arrives(3);
    expect(unread()).toBe(1);
    useReadStore.getState().markRead(CHANNEL, 2);
    expect(unread()).toBe(0);
  });

  it("stops counting as unread", async () => {
    // The badge once stayed at 1 for a message that no longer existed
    getMessagePage.mockResolvedValueOnce({
      messages: [msg(1), msg(2), msg(3)],
      next_cursor: null,
      head: 3,
    });
    await useMessageStore.getState().fetchChannelMessages(CHANNEL);
    await serverSays({ last_read_seq: 1, last_message_seq: 3, unread_count: 2 });
    deleted(3, 4);
    expect(useReadStore.getState().reads[CHANNEL].lastMessageAt).toBe(at(2));
    expect(unread()).toBe(1);
    expect(getReadStates).toHaveBeenCalledTimes(1);
  });

  it("changes nothing when it was already read", async () => {
    getMessagePage.mockResolvedValueOnce({
      messages: [msg(1), msg(2), msg(3)],
      next_cursor: null,
      head: 3,
    });
    await useMessageStore.getState().fetchChannelMessages(CHANNEL);
    await serverSays({ last_read_seq: 2, last_message_seq: 3, unread_count: 1 });
    deleted(1, 4);
    expect(unread()).toBe(1);
    expect(getReadStates).toHaveBeenCalledTimes(1);
  });

  it("asks the server when this tab does not hold the channel", async () => {
    // Never opened here: the badge came from the server's count alone
    await serverSays({ last_read_seq: 0, last_message_seq: 1, unread_count: 1 });
    getReadStates.mockResolvedValueOnce([
      {
        channel_id: CHANNEL,
        last_read_seq: 0,
        last_message_seq: 1,
        last_message_at: at(1),
        unread_count: 0,
      },
    ]);
    deleted(1, 2);
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(getReadStates).toHaveBeenCalledTimes(2);
    expect(unread()).toBe(0);
  });
});

describe("live messages and read state refreshes", () => {
  it("counts distinct messages delivered out of order", async () => {
    await serverSays({ last_read_seq: 2, last_message_seq: 2 });
    arrives(4);
    expect(unread()).toBe(1);
    arrives(3);
    expect(unread()).toBe(2);
  });

  it("counts a duplicate delivery only once during a refresh", async () => {
    await serverSays({ last_read_seq: 2, last_message_seq: 2 });
    const pending = serverSays({ last_read_seq: 2, last_message_seq: 2 });
    arrives(3);
    expect(unread()).toBe(1);
    arrives(3);
    await pending;
    expect(unread()).toBe(1);
    arrives(3);
    expect(unread()).toBe(1);
  });

  it("adds only arrivals the response has not counted", async () => {
    const pending = serverSays({ last_read_seq: 2, last_message_seq: 3, unread_count: 1 });
    arrives(4);
    arrives(3);
    await pending;
    expect(unread()).toBe(2);
    expect(useReadStore.getState().reads[CHANNEL].lastMessageAt).toBe(at(4));
  });

  it("keeps a local read and counts what arrived after it", async () => {
    const pending = serverSays({ last_message_seq: 3, unread_count: 3 });
    useReadStore.getState().markRead(CHANNEL, 3);
    arrives(4);
    await pending;
    expect(unread()).toBe(1);
    expect(useReadStore.getState().reads[CHANNEL].lastReadSeq).toBe(3);
  });

  it("uses the latest refresh when requests overlap", async () => {
    const first = serverSays({ last_message_seq: 4, unread_count: 4 });
    const second = serverSays({ last_read_seq: 4, last_message_seq: 4 });
    arrives(5);
    await first;
    expect(unread()).toBe(1);
    await second;
    expect(unread()).toBe(1);
    expect(useReadStore.getState().reads[CHANNEL].lastReadSeq).toBe(4);
  });

  it("ignores a refresh from the previous account", async () => {
    const pending = serverSays({ last_message_seq: 3, unread_count: 3 });
    arrives(4);
    useReadStore.getState().reset();
    await pending;
    expect(useReadStore.getState().reads).toEqual({});
    arrives(4);
    expect(unread()).toBe(1);
  });

  /** The gateway's snapshot after a reconnect, with one unread through 4. */
  const snapshot = () =>
    applySnapshot({
      channels: [],
      participants: {},
      voice_rosters: {},
      read_states: [
        {
          channel_id: CHANNEL,
          last_read_seq: 3,
          last_message_seq: 4,
          last_message_at: at(4),
          unread_count: 1,
        },
      ],
    });

  it("ignores a refresh asked for before a snapshot", async () => {
    const pending = serverSays({ last_message_seq: 3, unread_count: 3 });
    snapshot();
    await pending;
    expect(unread()).toBe(1);
  });

  it("counts on from a snapshot without counting its messages again", () => {
    arrives(4);
    snapshot();
    arrives(4);
    expect(unread()).toBe(1);
    arrives(5);
    expect(unread()).toBe(2);
  });
});

describe("a delete before the missed messages have arrived", () => {
  it("asks the server instead of counting only what it holds", async () => {
    getMessagePage.mockResolvedValueOnce({ messages: [msg(1)], next_cursor: null, head: 1 });
    await useMessageStore.getState().fetchChannelMessages(CHANNEL);
    // Back online: 2 and 3 were missed, and the catch-up has not answered yet
    vi.mocked(getChanges).mockReturnValue(new Promise(() => {}));
    await serverSays({ last_read_seq: 1, last_message_seq: 3, unread_count: 2 });
    getReadStates.mockResolvedValueOnce([
      { channel_id: CHANNEL, last_read_seq: 1, last_message_seq: 2, last_message_at: at(2), unread_count: 1 },
    ]);
    eventBus.emit({
      event_id: "e4",
      event_type: EventType.MESSAGE_UPDATE,
      sender_id: OTHER,
      target_type: TargetType.CHANNEL,
      target_id: CHANNEL,
      text: "",
      metadata: {
        action: EventAction.MESSAGE_DELETED,
        message_id: "m3",
        seq: 3,
        change_seq: 4,
      },
      timestamp: at(4),
    });
    await new Promise((resolve) => setTimeout(resolve));
    expect(useReadStore.getState().reads[CHANNEL].unread).toBe(1);
  });
});

it("moves activity back when the newest read messages are deleted", async () => {
  getMessagePage.mockResolvedValueOnce({
    messages: [msg(1), msg(2)], head: 2, next_cursor: null,
  });
  await useMessageStore.getState().fetchChannelMessages(CHANNEL);
  await serverSays({ last_read_seq: 2, last_message_seq: 2, last_message_at: at(2) });
  deleted(2, 3);
  expect(useReadStore.getState().reads[CHANNEL].lastMessageAt).toBe(at(1));
  deleted(1, 4);
  expect(useReadStore.getState().reads[CHANNEL].lastMessageAt).toBeNull();
  expect(getReadStates).toHaveBeenCalledOnce();
});

it("coalesces own messages without reading a later arrival", () => {
  vi.useFakeTimers();
  try {
    arrives(1, SELF);
    arrives(4);
    arrives(2, SELF);
    arrives(3, SELF);
    expect(unread()).toBe(1);
    expect(markChannelRead.mock.calls).toEqual([[CHANNEL, 1]]);
    vi.advanceTimersByTime(1500);
    expect(markChannelRead.mock.calls).toEqual([[CHANNEL, 1], [CHANNEL, 3]]);
  } finally {
    vi.useRealTimers();
  }
});
