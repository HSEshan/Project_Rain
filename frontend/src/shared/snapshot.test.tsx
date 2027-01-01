import { act, cleanup, render } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import AppInitializer from "../AppInitializer";
import { Queries } from "../test/queries";
import { useVoiceStore } from "../voice/voiceStore";
import { channelLists, seedChannels } from "../test/channels";
import { queryClient } from "./queryClient";
import { useReadStore } from "./readStore";
import { resetAllStores } from "./resetStores";
import { emitResync } from "./resync";
import { applySnapshot, snapshotUnavailable, type Snapshot } from "./snapshot";
import { ChannelType } from "./types";

const api = vi.hoisted(() => ({ get: vi.fn(), post: vi.fn() }));
vi.mock("./apiClientBase", () => ({ default: api, cancelAccountRequests: vi.fn() }));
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
  lists: {
    friends: [{ id: "ada", username: "Ada" }],
    incoming_requests: [{ id: "in" }],
    outgoing_requests: [{ id: "out" }],
    guilds: [{ id: "guild", name: "Guild" }],
    guild_invites: [{ invite_id: "invite" }],
  },
} as unknown as Snapshot;
const olderGateway: Snapshot = { ...snapshot, lists: undefined };

const LIST_ROUTES = [
  "/friendship/friends/me",
  "/friendship/friends/request/me",
  "/friendship/friends/request/outgoing",
  "/guilds/invites/me",
  "/guilds/me",
];
const listRequests = () =>
  api.get.mock.calls
    .map(([url]) => url as string)
    .filter((url) => LIST_ROUTES.includes(url))
    .sort();

/** The five lists as the hooks hold them. */
const lists = () => ({
  friends: queryClient.getQueryData(["friends", "list"]),
  incoming_requests: queryClient.getQueryData(["friends", "incoming"]),
  outgoing_requests: queryClient.getQueryData(["friends", "outgoing"]),
  guilds: queryClient.getQueryData(["guilds", "list"]),
  guild_invites: queryClient.getQueryData(["guilds", "invites"]),
});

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
    expect(listRequests()).toEqual([]);
    expect(lists()).toEqual(snapshot.lists);
  });

  it.each([
    ["an older gateway sends no lists", () => applySnapshot(olderGateway)],
    ["the gateway has no snapshot", () => snapshotUnavailable()],
  ])("asks rest_api for each list once when %s", async (_, answer) => {
    render(<AppInitializer />, { wrapper: Queries });
    await tick(500);
    expect(listRequests()).toEqual([]);
    answer();
    await tick(10_000);
    expect(listRequests()).toEqual(LIST_ROUTES);
  });

  it("does not trust lists from an earlier entry, however new they are", async () => {
    const { unmount } = render(<AppInitializer />, { wrapper: Queries });
    applySnapshot(snapshot);
    await tick(100);
    unmount();
    render(<AppInitializer />, { wrapper: Queries });
    snapshotUnavailable();
    await tick(100);
    expect(listRequests()).toEqual(LIST_ROUTES);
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
    expect(listRequests()).toEqual([]);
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
    expect(lists()).toEqual(snapshot.lists);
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
    expect(listRequests()).toEqual([]);
  });

  it("asks again for the lists an older gateway leaves out", async () => {
    applySnapshot(olderGateway);
    emitResync(true);
    await tick();
    expect(listRequests()).toEqual(LIST_ROUTES);
  });

  it("fetches all of it without a snapshot", async () => {
    emitResync(false);
    await tick();
    expect(conversationRequests().sort()).toEqual([...CONVERSATION_ROUTES].sort());
  });
});
