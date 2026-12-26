import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AppInitializer from "../utils/AppInitializer";
import { Queries } from "../test/queries";
import { useVoiceStore } from "../voice/voiceStore";
import { channelLists, seedChannels } from "../test/channels";
import { useReadStore } from "./readStore";
import { resetAllStores } from "./resetStores";
import { emitResync } from "./resync";
import { applySnapshot, snapshotUnavailable, type Snapshot } from "./snapshot";
import { ChannelType } from "./types";

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("../utils/apiClientBase", () => ({ default: api }));
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me" }) }),
}));

const snapshot = {
  channels: [{ id: "dm", type: ChannelType.DM, name: null }],
  read_states: [
    {
      channel_id: "dm",
      last_read_seq: 3,
      last_message_seq: 5,
      last_message_at: "2026-12-18T12:00:00Z",
      unread_count: 2,
    },
  ],
  participants: { dm: ["ada"] },
  voice_rosters: { dm: ["ada"] },
} as unknown as Snapshot;

const CONVERSATION_ROUTES = [
  "/channels/me",
  "/channels/me/read-states",
  "/channels/dm/voice/participants",
];
const conversationRequests = () =>
  api.get.mock.calls
    .map(([url]) => url as string)
    .filter((url) => CONVERSATION_ROUTES.includes(url));

const tick = (ms = 0) =>
  act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });

beforeEach(() => {
  vi.useFakeTimers();
  resetAllStores();
  api.get.mockReset().mockResolvedValue({ data: [] });
  api.post.mockReset().mockResolvedValue({ data: {} });
});

afterEach(() => {
  cleanup();
  vi.useRealTimers();
});

describe("a snapshot", () => {
  it("fills the stores its REST routes would", () => {
    applySnapshot(snapshot);

    expect(channelLists()).toEqual({
      channels: snapshot.channels,
      participants: { dm: ["ada"] },
    });
    expect(useReadStore.getState().reads.dm).toEqual({
      lastReadSeq: 3,
      newestSeq: 5,
      lastMessageAt: "2026-12-18T12:00:00Z",
      unread: 2,
    });
    expect(useVoiceStore.getState().getRoster("dm")).toEqual(["ada"]);
  });

  it("replaces what a reconnect finds stale", () => {
    seedChannels([{ id: "gone" } as Snapshot["channels"][number]]);
    useVoiceStore.setState({ rosters: { dm: ["ada", "left"] } });
    applySnapshot(snapshot);
    expect(channelLists()?.channels).toEqual(snapshot.channels);
    expect(useVoiceStore.getState().getRoster("dm")).toEqual(["ada"]);
  });

  it("does not mark the channel on screen unread", () => {
    useReadStore.getState().setActiveChannel("dm");
    applySnapshot(snapshot);
    expect(useReadStore.getState().reads.dm.unread).toBe(0);
  });
});

describe("the first load", () => {
  it("asks rest_api for none of it once a snapshot arrives", async () => {
    render(<AppInitializer />, { wrapper: Queries });
    await tick(500);
    applySnapshot(snapshot);
    await tick(10_000);
    expect(conversationRequests()).toEqual([]);
    // Friends and guilds are not in the snapshot
    expect(api.get).toHaveBeenCalled();
  });

  it("reads the friends lists again on every entry, however new they are", async () => {
    const friendReads = () =>
      api.get.mock.calls.filter(([url]) => url === "/friendship/friends/me").length;
    const { unmount } = render(<AppInitializer />, { wrapper: Queries });
    await tick(100);
    expect(friendReads()).toBe(1);
    unmount();
    render(<AppInitializer />, { wrapper: Queries });
    await tick(100);
    expect(friendReads()).toBe(2);
  });

  it("asks at once when the gateway has no snapshot", async () => {
    render(<AppInitializer />, { wrapper: Queries });
    await tick();
    expect(conversationRequests()).toEqual([]);
    snapshotUnavailable();
    await tick();
    expect(conversationRequests().sort()).toEqual([
      "/channels/me",
      "/channels/me/read-states",
    ]);
  });

  it("asks for nothing after signing out while it waits", async () => {
    const { unmount } = render(<AppInitializer />, { wrapper: Queries });
    await tick(500);
    unmount();
    await tick(10_000);
    expect(conversationRequests()).toEqual([]);
  });

  it("asks after 3 s when no socket ever answers", async () => {
    render(<AppInitializer />, { wrapper: Queries });
    await tick(2999);
    expect(conversationRequests()).toEqual([]);
    await tick(1);
    expect(conversationRequests()).toHaveLength(2);
  });
});

describe("a REST answer older than the snapshot", () => {
  // It was read before the snapshot, so it lacks what the snapshot has, and no
  // event is coming to put that back.
  const answerAfterSnapshot = async (
    fetch: () => Promise<void>,
    stale: unknown
  ) => {
    let answer: (response: { data: unknown }) => void = () => {};
    const held = new Promise((resolve) => (answer = resolve));
    api.get.mockReturnValue(held);
    api.post.mockReturnValue(held);
    const fetching = fetch();
    applySnapshot(snapshot);
    answer({ data: stale });
    await fetching;
  };

  it("does not clear an unread mark", async () => {
    await answerAfterSnapshot(useReadStore.getState().fetchReadStates, [
      { ...snapshot.read_states[0], last_message_seq: 3, unread_count: 0 },
    ]);
    expect(useReadStore.getState().reads.dm.unread).toBe(2);
  });

  it.each([
    ["on the first load", () => {}],
    ["later", () => void seedChannels([])],
  ])("does not remove a channel, %s", async (_, before) => {
    let answer: (response: { data: unknown }) => void = () => {};
    api.get.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    before();
    render(<AppInitializer />, { wrapper: Queries });
    snapshotUnavailable();
    await tick();
    expect(conversationRequests()).toContain("/channels/me");
    await tick();
    applySnapshot(snapshot);
    answer({ data: [] });
    await tick(10);
    expect(channelLists()?.channels).toEqual(snapshot.channels);
    expect(channelLists()?.participants).toEqual({ dm: ["ada"] });
  });
});

describe("a reconnect", () => {
  beforeEach(async () => {
    render(<AppInitializer />, { wrapper: Queries });
    applySnapshot(snapshot);
    await tick();
  });

  it("fetches nothing the snapshot already brought", async () => {
    emitResync(true);
    await tick();
    expect(conversationRequests()).toEqual([]);
  });

  it("fetches all of it without a snapshot", async () => {
    emitResync(false);
    await tick();
    expect(conversationRequests().sort()).toEqual([...CONVERSATION_ROUTES].sort());
  });
});
