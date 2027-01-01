import { GuildMemberStatus } from "../generated/api";
import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { emitResync } from "../shared/resync";
import { resetAllStores } from "../shared/resetStores";
import { guildFixture, seedGuilds } from "../test/guild";
import { notify } from "../test/notify";
import { Queries } from "../test/queries";
import {
  acceptInvite,
  declineInvite,
  dropGuild,
  dropMember,
  saveGuild,
  saveMember,
  useGuild,
  useGuildInvites,
  useGuildMembers,
  useGuilds,
} from "./queries";
import { GuildMemberRole, type GuildMember } from "./types";

const api = vi.hoisted(() => ({
  getGuildMembers: vi.fn(),
  getUserGuilds: vi.fn(),
  getMyGuildInvites: vi.fn(),
  postAcceptGuildInvite: vi.fn(),
  deleteGuildInvite: vi.fn(),
}));
vi.mock("./apiClient", () => api);

const guild = guildFixture({ name: "Games", owner_id: "1" });
const member: GuildMember = {
  guild_id: "g", user_id: "1", status: GuildMemberStatus.ACTIVE, role: GuildMemberRole.MEMBER, below_me: false,
};
const peer = { ...member, user_id: "2" };
const invite = {
  invite_id: "i", guild_id: "g", guild_name: guild.name,
  inviter_id: "1", inviter_username: "Sam", expires_at: "tomorrow",
};
const other = { ...invite, invite_id: "j", guild_id: "h" };

beforeEach(() => {
  vi.resetAllMocks();
  resetAllStores();
  api.getUserGuilds.mockResolvedValue([guild]);
  api.getGuildMembers.mockResolvedValue([member]);
  api.getMyGuildInvites.mockResolvedValue([invite, other]);
});

/** What the page of guild `g` shows, once everything has loaded. */
async function open() {
  const { result } = renderHook(
    () => ({
      guilds: useGuilds().data,
      members: useGuildMembers("g").data,
      invites: useGuildInvites().data,
    }),
    { wrapper: Queries }
  );
  await waitFor(() => {
    expect(result.current.guilds).toBeDefined();
    expect(result.current.members).toBeDefined();
    expect(result.current.invites).toBeDefined();
  });
  vi.clearAllMocks();
  return result;
}

/** Long enough for an answer to reach the components. */
const settle = () =>
  act(async () => { await new Promise((resolve) => setTimeout(resolve, 10)); });

function late<T>(value: T) {
  let finish!: () => void;
  const answer = new Promise<T>((resolve) => { finish = () => resolve(value); });
  return { answer, finish };
}

it.each(["guild_invite_received", "guild_invite_removed"])("reads only the invites again on %s", async (action) => {
  const page = await open();
  api.getMyGuildInvites.mockResolvedValue([other]);
  act(() => notify({ action }));
  await waitFor(() => expect(page.current.invites).toEqual([other]));
  expect(api.getUserGuilds).not.toHaveBeenCalled();
});

it("reads the guild and its members again on a guild update", async () => {
  const page = await open();
  const renamed = { ...guild, name: "Music" };
  api.getUserGuilds.mockResolvedValue([renamed]);
  api.getGuildMembers.mockResolvedValue([member, peer]);
  act(() => notify({ action: "guild_updated", guild_id: "g" }));
  await waitFor(() => expect(page.current).toMatchObject({ guilds: [renamed], members: [member, peer] }));
  expect(api.getMyGuildInvites).not.toHaveBeenCalled();
});

it("drops the offers for a guild joined in another tab", async () => {
  api.getUserGuilds.mockResolvedValue([]);
  const page = await open();
  api.getUserGuilds.mockResolvedValue([guild]);
  api.getMyGuildInvites.mockResolvedValue([other]);
  act(() => notify({ channels_changed: true, guild_id: "g" }));
  await waitFor(() => expect(page.current).toMatchObject({ guilds: [guild], invites: [other] }));
});

it("does not ask for the members after being removed", async () => {
  const page = await open();
  api.getUserGuilds.mockResolvedValue([]);
  act(() => notify({ channels_changed: true, guild_id: "g" }));
  await waitFor(() => expect(page.current.guilds).toEqual([]));
  await settle();
  expect(api.getGuildMembers).not.toHaveBeenCalled();
});

it("does not trust a member list from before you left and rejoined", async () => {
  api.getUserGuilds.mockResolvedValue([]);
  await open();
  api.getGuildMembers.mockResolvedValue([member, peer]);
  // The event's read is cut short by the one that accepting starts
  const joined = late([guild]);
  api.getUserGuilds
    .mockReturnValueOnce(new Promise(() => {}))
    .mockReturnValue(joined.answer);
  act(() => notify({ channels_changed: true, guild_id: "g" }));
  await settle();
  const accepting = acceptInvite(invite);
  await settle();
  joined.finish();
  await act(() => accepting);
  const { result } = renderHook(() => useGuildMembers("g").data, { wrapper: Queries });
  await waitFor(() => expect(result.current).toEqual([member, peer]));
});

it("does not bring back an invite used while the invites were being read", async () => {
  api.getMyGuildInvites.mockResolvedValue([]);
  const page = await open();
  const old = late([invite]);
  api.getMyGuildInvites.mockReturnValueOnce(old.answer).mockResolvedValue([]);
  act(() => notify({ action: "guild_invite_received" }));
  await settle();
  act(() => notify({ channels_changed: true, guild_id: "g" }));
  old.finish();
  await settle();
  expect(page.current.invites).toEqual([]);
});

it("ignores channel changes outside guilds and incomplete updates", async () => {
  await open();
  notify({ channels_changed: true });
  notify({ action: "guild_updated" });
  await settle();
  for (const read of Object.values(api)) expect(read).not.toHaveBeenCalled();
});

it("reads everything again after reconnecting", async () => {
  const page = await open();
  api.getUserGuilds.mockResolvedValue([]);
  api.getGuildMembers.mockResolvedValue([]);
  api.getMyGuildInvites.mockResolvedValue([]);
  act(() => emitResync());
  await waitFor(() => expect(page.current).toEqual({ guilds: [], members: [], invites: [] }));
});

it("is not done accepting an invite until it has the guild", async () => {
  api.getUserGuilds.mockResolvedValue([]);
  const page = await open();
  const joined = late([guild]);
  api.getUserGuilds.mockReturnValue(joined.answer);
  api.getMyGuildInvites.mockResolvedValue([other]);
  const done = vi.fn();
  const accepting = acceptInvite(invite).then(done);
  await settle();
  expect(done).not.toHaveBeenCalled();
  joined.finish();
  await act(() => accepting);
  expect(api.postAcceptGuildInvite).toHaveBeenCalledWith("g", "i");
  await waitFor(() => expect(page.current).toMatchObject({ guilds: [guild], invites: [other] }));
});

it("keeps an invite until the decline succeeds", async () => {
  const page = await open();
  api.deleteGuildInvite.mockRejectedValueOnce(new Error("offline"));
  await expect(declineInvite(invite)).rejects.toThrow("offline");
  await settle();
  expect(page.current.invites).toEqual([invite, other]);
  api.getMyGuildInvites.mockReturnValue(new Promise(() => {}));
  await act(() => declineInvite(invite));
  await waitFor(() => expect(page.current.invites).toEqual([other]));
});

it("shows our own changes before the server is asked again", async () => {
  const second = { ...guild, id: "h" };
  const renamed = { ...guild, name: "Music" };
  const admin = { ...member, role: GuildMemberRole.ADMIN };
  api.getGuildMembers.mockResolvedValue([member, peer]);
  const page = await open();
  // No answer comes: what shows is what the change itself put there
  api.getUserGuilds.mockReturnValue(new Promise(() => {}));
  api.getGuildMembers.mockReturnValue(new Promise(() => {}));

  void saveGuild(second);
  void saveGuild(renamed);
  void saveMember(admin);
  await waitFor(() => expect(page.current).toMatchObject({ guilds: [renamed, second], members: [admin, peer] }));
  void dropGuild("g");
  void dropMember("g", "2");
  await waitFor(() => expect(page.current).toMatchObject({ guilds: [second], members: [admin] }));
});

it("a read from before a change cannot undo it", async () => {
  const page = await open();
  const old = late([guild]);
  api.getUserGuilds.mockReturnValueOnce(old.answer).mockResolvedValue([]);
  act(() => notify({ action: "guild_updated", guild_id: "g" }));
  await settle();
  void dropGuild("g");
  await waitFor(() => expect(page.current.guilds).toEqual([]));
  old.finish();
  await settle();
  expect(page.current.guilds).toEqual([]);
});

it("does not render one guild again when another changes", async () => {
  seedGuilds([guild, { ...guild, id: "h" }]);
  const rendered = vi.fn();
  renderHook(() => rendered(useGuild("g")?.name), { wrapper: Queries });
  rendered.mockClear();
  seedGuilds([guild, { ...guild, id: "h", name: "Music" }]);
  await settle();
  expect(rendered).not.toHaveBeenCalled();
  seedGuilds([{ ...guild, name: "Chess" }]);
  await settle();
  expect(rendered).toHaveBeenLastCalledWith("Chess");
});

it("does not let an old member read clear invalidation during a membership change", async () => {
  const old = late([member]);
  const guilds = late([]);
  seedGuilds([guild]);
  const list = renderHook(() => useGuilds(), { wrapper: Queries });
  api.getGuildMembers.mockReturnValueOnce(old.answer).mockResolvedValue([peer]);
  api.getUserGuilds.mockReturnValueOnce(guilds.answer);
  const view = renderHook(() => useGuildMembers("g"), { wrapper: Queries });
  expect(api.getGuildMembers).toHaveBeenCalledOnce();
  view.unmount();
  act(() => notify({ channels_changed: true, guild_id: "g" }));
  await waitFor(() => expect(api.getUserGuilds).toHaveBeenCalledOnce());
  old.finish();
  await settle();
  guilds.finish();
  await waitFor(() => expect(list.result.current.data).toEqual([]));
  // Rejoining can restore the guild from a snapshot without a member list.
  act(() => { seedGuilds([guild]); });
  const next = renderHook(() => useGuildMembers("g"), { wrapper: Queries });
  await waitFor(() => expect(next.result.current.data).toEqual([peer]));
});
