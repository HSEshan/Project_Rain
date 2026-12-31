import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { Queries } from "../test/queries";
import { useGuildDialogs } from "./guildDialogs";
import GuildSettingsModal from "./GuildSettingsModal";
import { notify } from "../test/notify";
import { guildFixture, ownerView, seedGuilds } from "../test/guild";

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me" }) }),
}));
const post = vi.hoisted(() => vi.fn());
vi.mock("../shared/apiClientBase", () => ({ default: { post } }));
const guild = guildFixture({ owner_id: "me", ...ownerView });
const list = vi.fn();
const lift = vi.fn();
vi.mock("./apiClient", async (importOriginal) => ({
  ...await importOriginal<typeof import("./apiClient")>(),
  getGuildBans: () => list(),
  getUserGuilds: async () => [guild],
  getGuildMembers: async () => [],
  deleteGuildBan: () => lift(),
}));

it("lifts a ban once however often the button is pressed", async () => {
  list.mockResolvedValueOnce([{ user_id: "x", username: "banned", created_at: "" }]);
  lift.mockReturnValue(new Promise(() => {}));
  seedGuilds([guild]);
  useGuildDialogs.setState({ settingsModalGuildId: "g" });
  await act(async () => {
    render(<MemoryRouter><GuildSettingsModal /></MemoryRouter>, { wrapper: Queries });
  });
  fireEvent.click(screen.getByText("Lift ban"));
  fireEvent.click(screen.getByText("Lift ban"));
  expect(lift).toHaveBeenCalledTimes(1);
});

async function openSettings() {
  seedGuilds([guild]);
  useGuildDialogs.setState({ settingsModalGuildId: "g" });
  list.mockResolvedValueOnce([]).mockResolvedValue([{ user_id: "u", username: "Sam" }]);
  await act(async () => {
    render(<MemoryRouter><GuildSettingsModal /></MemoryRouter>, { wrapper: Queries });
  });
}

it("refreshes the open ban list on a guild update", async () => {
  await openSettings();
  await act(async () => notify({ action: "guild_updated", guild_id: "g" }));
  expect(screen.queryByText("Sam")).toBeTruthy();
});

it("bans by username and reloads the list", async () => {
  await openSettings();
  post.mockResolvedValueOnce({ status: 204 });
  fireEvent.change(screen.getByLabelText("Username"), { target: { value: " Sam " } });
  fireEvent.click(screen.getByText("Ban"));
  expect(post).toHaveBeenCalledWith("/guilds/g/bans", { username: "Sam" });
  expect(await screen.findByText("Sam")).toBeTruthy();
});

it.each([[403, "Not allowed"], [404, "No such user"]])("shows a %i ban error", async (status, detail) => {
  await openSettings();
  post.mockRejectedValueOnce({ response: { status, data: { detail } } });
  fireEvent.change(screen.getByLabelText("Username"), { target: { value: "Sam" } });
  fireEvent.click(screen.getByText("Ban"));
  expect(await screen.findByText(detail + ".")).toBeTruthy();
});
