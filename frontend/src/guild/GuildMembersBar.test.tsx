import { GuildMemberStatus } from "../generated/api";
import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { useUserStore } from "../shared/userStore";
import { useUiStore } from "../shared/uiStore";
import { Queries } from "../test/queries";
import GuildMembersBar from "./GuildMembersBar";
import { GuildMemberRole, type GuildMember } from "./types";
import { adminView, guildFixture, seedGuilds, seedMembers } from "../test/guild";

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me" }) }),
}));

const patchRole = vi.fn();
vi.mock("./apiClient", () => ({
  patchGuildMemberRole: () => patchRole(),
  getUserGuilds: async () => [guildFixture(adminView)],
  getGuildMembers: async () => [self, peer],
}));

const self = { guild_id: "g", user_id: "me", role: GuildMemberRole.ADMIN, status: GuildMemberStatus.ACTIVE, below_me: false };
const peer = { ...self, user_id: "1", role: GuildMemberRole.MEMBER, below_me: true };
const fetchUsers = vi.fn();
/** The cache tells components a timer later. */
const settle = () => act(async () => { await new Promise((r) => setTimeout(r, 5)); });
const change = async (members: GuildMember[]) => {
  seedMembers("g", members);
  await settle();
};

beforeEach(() => {
  useUserStore.setState({ fetchUsers });
  seedGuilds([guildFixture(adminView)]);
  seedMembers("g", [self, peer]);
  render(<GuildMembersBar guildId="g" />, { wrapper: Queries });
});

it("loads names when a different member replaces one who left", async () => {
  await change([self, { ...peer, user_id: "2" }]);
  expect(fetchUsers).toHaveBeenLastCalledWith(["me", "2"]);
});

it("drops a ban confirmation when its target disappears", async () => {
  fireEvent.click(screen.getByLabelText("Manage member"));
  fireEvent.click(screen.getByText("Ban"));
  await change([self]);
  await change([self, peer]);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("closes the dialog when the row no longer offers Manage", async () => {
  fireEvent.click(screen.getByLabelText("Manage member"));
  await change([self, { ...peer, role: GuildMemberRole.ADMIN, below_me: false }]);
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("offers nothing to act on once the viewer is demoted", async () => {
  seedGuilds([guildFixture()]);
  await settle();
  expect(screen.queryByLabelText("Manage member")).toBeNull();
});

it("a previous role edit cannot close another visit to the same member", async () => {
  let finish!: () => void;
  patchRole.mockReturnValueOnce(new Promise(resolve => {
    finish = () => resolve({ ...peer, role: GuildMemberRole.MODERATOR, below_me: true });
  }));
  fireEvent.click(screen.getByLabelText("Manage member"));
  fireEvent.click(screen.getByText("Moderator"));
  fireEvent.keyDown(document, { key: "Escape" });
  fireEvent.click(screen.getByLabelText("Manage member"));
  await act(async () => finish());
  expect(screen.queryByRole("dialog")).not.toBeNull();
});

it("keeps a closed drawer out of the tab order, and Escape closes an open one", () => {
  const panel = screen.getByLabelText("Members");
  expect(panel.className).toMatch(/(^| )invisible( |$)/);
  act(() => useUiStore.getState().setMembersOpen(true));
  expect(document.activeElement).toBe(panel);
  fireEvent.keyDown(document, { key: "Escape" });
  expect(useUiStore.getState().membersOpen).toBe(false);
});
