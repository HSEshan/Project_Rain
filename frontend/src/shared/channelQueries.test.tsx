import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { channelLists, seedChannels } from "../test/channels";
import { notify } from "../test/notify";
import { Queries } from "../test/queries";
import { useVoiceStore } from "../voice/voiceStore";
import {
  dropChannel,
  saveChannel,
  useChannels,
  useFindDM,
  useLoadChannels,
  useParticipants,
} from "./channelQueries";
import { resetAllStores } from "./resetStores";
import { emitResync } from "./resync";
import { ChannelType } from "./types";

const api = vi.hoisted(() => ({
  getChannelParticipants: vi.fn(),
  getUserChannels: vi.fn(),
}));
vi.mock("./channelApiClient", () => api);

const dm = {
  id: "dm", type: ChannelType.DM, created_at: "today",
  name: null, description: null, owner_id: null, guild_id: null,
};
const group = { ...dm, id: "group", type: ChannelType.GROUP_DM };
const text = { ...dm, id: "text", type: ChannelType.GUILD_TEXT, guild_id: "g" };

beforeEach(() => {
  vi.resetAllMocks();
  resetAllStores();
  api.getUserChannels.mockResolvedValue([group, text, dm]);
  api.getChannelParticipants.mockResolvedValue({ group: ["a", "b"], dm: ["a"] });
});

/** The signed-in shell (`load`) with a view in it. */
function open(load = true) {
  return renderHook(
    () => {
      useLoadChannels(load);
      return { list: useChannels(), people: useParticipants(), findDM: useFindDM() };
    },
    { wrapper: Queries }
  ).result;
}

/** Long enough for an answer to reach the components. */
const settle = () =>
  act(async () => { await new Promise((resolve) => setTimeout(resolve, 10)); });

it("reads the channels, and who is in the direct ones", async () => {
  const page = open();
  await waitFor(() => expect(page.current.list.data).toEqual([group, text, dm]));
  expect(page.current.findDM("a")).toEqual(dm);
  expect(page.current.findDM("b")).toBeUndefined();
  expect(api.getChannelParticipants).toHaveBeenCalledWith(["group", "dm"]);
});

it("a view does not ask by itself while the snapshot is awaited", async () => {
  const page = open(false);
  await settle();
  expect(api.getUserChannels).not.toHaveBeenCalled();
  expect(page.current.list.isPending).toBe(true);
});

it.each([
  ["a membership change", () => notify({ channels_changed: true })],
  ["a group's new name or people", () => notify({ action: "group_dm_updated", channel_id: "group" })],
  ["a reconnect without a snapshot", () => emitResync()],
])("reads both again after %s", async (_, happen) => {
  seedChannels([text]);
  const page = open();
  const renamed = { ...group, name: "New" };
  api.getUserChannels.mockResolvedValue([renamed]);
  api.getChannelParticipants.mockResolvedValue({ group: ["b"] });
  act(happen);
  await waitFor(() => expect(page.current.list.data).toEqual([renamed]));
  expect(page.current.people).toEqual({ group: ["b"] });
});

it("ignores unrelated notifications", async () => {
  seedChannels([dm]);
  open();
  notify({ action: "friends_changed" });
  await settle();
  expect(api.getUserChannels).not.toHaveBeenCalled();
});

it("asks for no participants when there are only guild channels", async () => {
  api.getUserChannels.mockResolvedValue([text]);
  const page = open();
  await waitFor(() => expect(page.current.list.isSuccess).toBe(true));
  expect(api.getChannelParticipants).not.toHaveBeenCalled();
});

it("recovers from a failed first load", async () => {
  api.getUserChannels.mockRejectedValueOnce(new Error("offline"));
  const page = open();
  await waitFor(() => expect(page.current.list.isLoadingError).toBe(true));
  act(() => void page.current.list.refetch());
  await waitFor(() => expect(page.current.list.data).toHaveLength(3));
});

it("shows our own changes before the server is asked again", async () => {
  seedChannels([dm, text], { dm: ["a"] });
  api.getUserChannels.mockReturnValue(new Promise(() => {}));
  open();
  const renamed = { ...text, name: "New" };
  void saveChannel(group, ["b"]);
  void saveChannel(renamed);
  void dropChannel("dm");
  expect(channelLists()).toMatchObject({
    channels: [renamed, group],
    participants: { group: ["b"] },
  });
});

const inCall = () => {
  const leave = vi.fn(async () => {});
  useVoiceStore.setState({ activeChannelId: "dm", leave });
  return leave;
};

it.each([
  ["the channels", api.getUserChannels],
  ["who is in them", api.getChannelParticipants],
])("a failed read of %s keeps the list, and the call", async (_, read) => {
  seedChannels([dm], { dm: ["a"] });
  const page = open();
  const leave = inCall();
  read.mockRejectedValue(new Error("502"));
  act(() => notify({ channels_changed: true }));
  await waitFor(() => expect(page.current.list.isError).toBe(true));
  expect(channelLists()).toEqual({ channels: [dm], participants: { dm: ["a"] } });
  expect(leave).not.toHaveBeenCalled();
});

it("leaves the call only when its channel is gone", async () => {
  seedChannels([dm, text]);
  open();
  const leave = inCall();
  void dropChannel("text");
  await settle();
  expect(leave).not.toHaveBeenCalled();
  api.getUserChannels.mockResolvedValue([text]);
  act(() => notify({ channels_changed: true }));
  await waitFor(() => expect(leave).toHaveBeenCalled());
});
