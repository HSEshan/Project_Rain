import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { notify } from "../test/notify";
import { emitResync } from "../shared/resync";
import { useGuildStore } from "./guildStore";
import { GuildMemberRole } from "./types";

const api = vi.hoisted(() => ({
  getGuildMembers: vi.fn(),
  getUserGuilds: vi.fn(),
  getMyGuildInvites: vi.fn(),
  postAcceptGuildInvite: vi.fn(),
  deleteGuildInvite: vi.fn(),
}));
vi.mock("./apiClient", () => api);

const store = useGuildStore.getState;
const guild = {
  id: "g", name: "Games", description: "", owner_id: "1",
  created_at: "today", updated_at: "today",
};
const member = {
  guild_id: "g", user_id: "1", status: "active", role: GuildMemberRole.MEMBER,
};
const invite = {
  invite_id: "i", guild_id: "g", guild_name: guild.name,
  inviter_id: "1", inviter_username: "Sam", expires_at: "tomorrow",
};
const other = { ...invite, invite_id: "j", guild_id: "h" };

beforeEach(() => {
  vi.resetAllMocks();
  store().reset();
  api.getUserGuilds.mockResolvedValue([guild]);
  api.getGuildMembers.mockResolvedValue([member]);
  api.getMyGuildInvites.mockResolvedValue([invite, other]);
});
afterEach(() => { vi.restoreAllMocks(); });

it("refreshes incoming invites and drops only the one removed elsewhere", async () => {
  notify({ action: "guild_invite_received" });
  await vi.waitFor(() => expect(store().invites).toEqual([invite, other]));
  notify({ action: "guild_invite_removed", invite_id: "i" });
  expect(store().invites).toEqual([other]);
  expect(api.getUserGuilds).not.toHaveBeenCalled();
});

it("refreshes the guild and its roster on a guild update", async () => {
  notify({ action: "guild_updated", guild_id: "g" });
  await vi.waitFor(() => expect(store().getMembers("g")).toEqual([member]));
  expect(store().getGuild("g")).toEqual(guild);
  expect(api.getGuildMembers).toHaveBeenCalledWith("g");
});

it("clears all offers for a guild joined elsewhere and loads its members", async () => {
  useGuildStore.setState({ invites: [invite, other, { ...invite, invite_id: "k" }] });
  notify({ channels_changed: true, guild_id: "g" });
  await vi.waitFor(() => expect(store().getMembers("g")).toEqual([member]));
  expect(store().invites).toEqual([other]);
});

it("skips the roster after losing membership", async () => {
  store().addGuild(guild);
  api.getUserGuilds.mockResolvedValue([]);
  notify({ channels_changed: true, guild_id: "g" });
  await vi.waitFor(() => expect(store().guilds).toEqual([]));
  expect(api.getGuildMembers).not.toHaveBeenCalled();
});

it("ignores channel changes outside guilds and incomplete updates", () => {
  notify({ channels_changed: true });
  notify({ action: "guild_updated" });
  expect(api.getUserGuilds).not.toHaveBeenCalled();
  expect(api.getGuildMembers).not.toHaveBeenCalled();
});

it("reloads guilds and invites after reconnecting", async () => {
  emitResync();
  await vi.waitFor(() => expect(store().invites).toEqual([invite, other]));
  expect(store().guilds).toEqual([guild]);
});

it("accepts an invite and makes the guild available before navigation", async () => {
  await store().fetchInvites();
  await store().acceptInvite(invite);
  expect(api.postAcceptGuildInvite).toHaveBeenCalledWith("g", "i");
  expect(store().invites).toEqual([other]);
  expect(store().getGuild("g")).toEqual(guild);
});

it("keeps an invite until the decline succeeds", async () => {
  await store().fetchInvites();
  api.deleteGuildInvite.mockRejectedValueOnce(new Error("offline"));
  await expect(store().declineInvite(invite)).rejects.toThrow("offline");
  expect(store().invites).toEqual([invite, other]);
  await store().declineInvite(invite);
  expect(api.deleteGuildInvite).toHaveBeenCalledWith("g", "i");
  expect(store().invites).toEqual([other]);
  expect(api.getUserGuilds).not.toHaveBeenCalled();
});

it("deduplicates additions and limits replacement and removal to one guild", () => {
  const second = { ...guild, id: "h" };
  store().addGuild(guild);
  store().addGuild(second);
  store().addGuild(guild);
  const renamed = { ...guild, name: "Music" };
  store().replaceGuild(renamed);
  expect(store().guilds).toEqual([renamed, second]);
  store().removeGuild("g");
  expect(store().guilds).toEqual([second]);
});

it("changes roles and removes members only within the affected guild", () => {
  const peer = { ...member, user_id: "2" };
  const elsewhere = { ...member, guild_id: "h" };
  useGuildStore.setState({ members: { g: [member, peer], h: [elsewhere] } });
  const admin = { ...member, role: GuildMemberRole.ADMIN };
  store().setMember(admin);
  expect(store().getMembers("g")).toEqual([admin, peer]);
  store().removeMember("g", "1");
  expect(store().members).toEqual({ g: [peer], h: [elsewhere] });
});

it("clears initial errors on recovery and retains loaded guilds on later failures", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const offline = new Error("offline");
  api.getUserGuilds.mockRejectedValueOnce(offline);
  await store().fetchUserGuilds();
  expect(store()).toMatchObject({ guildsError: true, guildsLoaded: false });
  await store().fetchUserGuilds();
  api.getUserGuilds.mockRejectedValueOnce(offline);
  await store().fetchUserGuilds();
  expect(store()).toMatchObject({ guildsError: false, guildsLoaded: true, guilds: [guild] });
});
