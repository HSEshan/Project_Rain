import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { useUserStore } from "../shared/userStore";
import { useUiStore } from "../shared/uiStore";
import { useGuildStore } from "./guildStore";
import GuildMembersBar from "./GuildMembersBar";
import { GuildMemberRole } from "./types";
import { adminView, guildFixture } from "../test/guild";

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me" }) }),
}));

const patchRole = vi.fn();
vi.mock("./apiClient", () => ({
  patchGuildMemberRole: () => patchRole(),
}));

const self = { guild_id: "g", user_id: "me", role: GuildMemberRole.ADMIN, status: "active", below_me: false };
const peer = { ...self, user_id: "1", role: GuildMemberRole.MEMBER, below_me: true };
const fetchUsers = vi.fn();

beforeEach(() => {
  useUserStore.setState({ fetchUsers });
  useGuildStore.setState({ guilds: [guildFixture(adminView)], members: { g: [self, peer] } });
  render(<GuildMembersBar guildId="g" />);
});

it("loads names when a different member replaces one who left", () => {
  act(() => useGuildStore.setState({ members: { g: [self, { ...peer, user_id: "2" }] } }));
  expect(fetchUsers).toHaveBeenLastCalledWith(["me", "2"]);
});

it("drops a ban confirmation when its target disappears", () => {
  fireEvent.click(screen.getByLabelText("Manage member"));
  fireEvent.click(screen.getByText("Ban"));
  act(() => useGuildStore.setState({ members: { g: [self] } }));
  act(() => useGuildStore.setState({ members: { g: [self, peer] } }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("closes the dialog when the row no longer offers Manage", () => {
  fireEvent.click(screen.getByLabelText("Manage member"));
  act(() => useGuildStore.getState().setMember({ ...peer, role: GuildMemberRole.ADMIN, below_me: false }));
  expect(screen.queryByRole("dialog")).toBeNull();
});

it("offers nothing to act on once the viewer is demoted", () => {
  act(() => useGuildStore.setState({ guilds: [guildFixture()] }));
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
