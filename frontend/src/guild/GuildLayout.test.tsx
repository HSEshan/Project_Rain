import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { notify } from "../test/notify";
import { emitResync } from "../shared/resync";
import { GuildLayout } from "./GuildLayout";
import { Queries } from "../test/queries";
import { readGuildsAgain } from "./queries";
import { guildFixture, seedGuilds } from "../test/guild";

vi.mock("../voice/voiceStore", () => ({ useVoiceStore: () => ({ rosters: {} }) }));
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me" }) }),
}));
const guilds = ["a", "b"].map((id) => guildFixture({ id, name: id }));
const api = vi.hoisted(() => ({ getUserGuilds: vi.fn(), getGuildMembers: vi.fn() }));
vi.mock("./apiClient", () => api);

beforeEach(() => {
  api.getUserGuilds.mockReset().mockResolvedValue(guilds);
  api.getGuildMembers.mockReset().mockResolvedValue([]);
  seedGuilds(guilds);
});

function showGuild() {
  const router = createMemoryRouter([{ path: "/guild/:guildId", element: <GuildLayout /> }, { path: "/guild", element: <p>picker</p> }],
    { initialEntries: ["/guild/a"] });
  render(<RouterProvider router={router} />, { wrapper: Queries });
  return router;
}

it("refreshes the visible roster after reconnect even with a channel snapshot", async () => {
  showGuild();
  await waitFor(() => expect(api.getGuildMembers).toHaveBeenCalledWith("a"));
  api.getGuildMembers.mockClear();
  await act(async () => emitResync(true));
  await waitFor(() => expect(api.getGuildMembers).toHaveBeenCalledWith("a"));
});

it("requires a fresh leave confirmation after history navigation", async () => {
  const router = showGuild();
  fireEvent.click(screen.getByText("Leave guild"));
  await act(async () => { await router.navigate("/guild/b"); });
  expect(screen.queryByText("Click again to leave")).toBeNull();
});

it("sends you to the picker once the guild is no longer yours", async () => {
  showGuild();
  api.getUserGuilds.mockResolvedValue([]);
  act(() => notify({ channels_changed: true, guild_id: "a" }));
  expect(await screen.findByText("picker")).toBeTruthy();
});

it("waits for the list being read before sending away someone who just joined", async () => {
  seedGuilds([]);
  await readGuildsAgain(); // from outside the app's pages: only marks it stale
  showGuild();
  expect(await screen.findByText("Leave guild")).toBeTruthy();
  expect(screen.queryByText("picker")).toBeNull();
});
