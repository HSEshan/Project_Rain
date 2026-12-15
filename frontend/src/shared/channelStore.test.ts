import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { notify } from "../test/notify";
import { emitResync } from "./resync";
import { ChannelType } from "./types";
import { useChannelStore } from "./channelStore";

const api = vi.hoisted(() => ({
  getChannel: vi.fn(),
  getChannelParticipants: vi.fn(),
  getUserChannels: vi.fn(),
}));
vi.mock("./channelApiClient", () => api);

const store = useChannelStore.getState;
const dm = { id: "dm", type: ChannelType.DM, created_at: "today" };
const group = { ...dm, id: "group", type: ChannelType.GROUP_DM };
const text = { ...dm, id: "text", type: ChannelType.GUILD_TEXT, guild_id: "g" };

beforeEach(() => {
  vi.resetAllMocks();
  store().reset();
});
afterEach(() => { vi.restoreAllMocks(); });

it("replaces membership and looks up participants only for direct channels", async () => {
  store().addChannel({ ...dm, id: "old" });
  api.getUserChannels.mockResolvedValue([group, text, dm]);
  api.getChannelParticipants.mockResolvedValue({ group: ["a", "b"], dm: ["a"] });
  notify({ channels_changed: true });
  await vi.waitFor(() => expect(store().getDMChannelWithUser("a")).toEqual(dm));
  expect(store().getDMChannelWithUser("b")).toBeUndefined();
  expect(store().getChannel("old")).toBeUndefined();
  expect(store().getGuildChannels("g")).toEqual([text]);
  expect(api.getChannelParticipants).toHaveBeenCalledWith(["group", "dm"]);
});

it("refreshes a renamed group and its participants without replacing other DMs", async () => {
  store().setChannels([dm, group]);
  store().setParticipants("dm", ["a"]);
  const renamed = { ...group, name: "New" };
  api.getChannel.mockResolvedValue(renamed);
  api.getChannelParticipants.mockResolvedValue({ group: ["b"] });
  notify({ action: "group_dm_updated", channel_id: "group" });
  await vi.waitFor(() => expect(store().getChannel("group")).toEqual(renamed));
  expect(api.getChannel).toHaveBeenCalledWith("group");
  expect(store().participants).toEqual({ dm: ["a"], group: ["b"] });
  expect(api.getUserChannels).not.toHaveBeenCalled();
});

it("ignores unrelated notifications and group updates without an id", () => {
  notify({ action: "friends_changed" });
  notify({ action: "group_dm_updated" });
  for (const request of Object.values(api)) expect(request).not.toHaveBeenCalled();
});

it("skips participant requests when resync finds only guild channels", async () => {
  api.getUserChannels.mockResolvedValue([text]);
  emitResync();
  await vi.waitFor(() => expect(store().channelsStatus).toBe("ready"));
  expect(store().getDMChannels()).toEqual([]);
  expect(api.getChannelParticipants).not.toHaveBeenCalled();
});

it("recovers from a failed first load and keeps a ready list on refresh failure", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  api.getUserChannels.mockRejectedValue(new Error("offline"));
  await store().fetchUserChannels();
  expect(store().channelsStatus).toBe("error");
  api.getUserChannels.mockResolvedValueOnce([dm]);
  await store().fetchUserChannels();
  await store().fetchUserChannels();
  expect(store().channelsStatus).toBe("ready");
  expect(store().getDMChannels()).toEqual([dm]);
});
