import { act, fireEvent, render, screen } from "@testing-library/react";
import { createMemoryRouter, RouterProvider } from "react-router-dom";
import { beforeEach, expect, it, vi } from "vitest";
import { emitResync } from "../shared/resync";
import { GuildLayout } from "./GuildLayout";
import { useGuildStore } from "./guildStore";
import { GuildMemberRole } from "./types";
import { guildFixture } from "../test/guild";

vi.mock("../voice/voiceStore", () => ({ useVoiceStore: () => ({ rosters: {} }) }));
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me" }) }),
}));
const guilds = ["a", "b"].map(id => guildFixture({ id, name: id }));
const fetchGuildMembers = vi.fn();
const member = { user_id: "me", role: GuildMemberRole.MEMBER, status: "active", below_me: false };

beforeEach(() => {
  fetchGuildMembers.mockClear();
  useGuildStore.setState({
    guilds, fetchGuildMembers, fetchUserGuilds: vi.fn(), fetchInvites: vi.fn(),
    members: { a: [{ ...member, guild_id: "a" }], b: [{ ...member, guild_id: "b" }] },
  });
});

function showGuild() {
  const router = createMemoryRouter([{ path: "/guild/:guildId", element: <GuildLayout /> }],
    { initialEntries: ["/guild/a"] });
  render(<RouterProvider router={router} />);
  return router;
}

it("refreshes the visible roster after reconnect even with a channel snapshot", async () => {
  showGuild();
  fetchGuildMembers.mockClear();
  await act(async () => emitResync(true));
  expect(fetchGuildMembers).toHaveBeenCalledWith("a");
});

it("requires a fresh leave confirmation after history navigation", async () => {
  const router = showGuild();
  fireEvent.click(screen.getByText("Leave guild"));
  await act(async () => { await router.navigate("/guild/b"); });
  expect(screen.queryByText("Click again to leave")).toBeNull();
});
