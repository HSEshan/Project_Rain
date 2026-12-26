import { render, screen } from "@testing-library/react";
import { MemoryRouter, Route, Routes } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { adminView, guildFixture, memberView, ownerView, seedGuilds } from "../test/guild";
import GuildChannelsBar from "./GuildChannelsBar";
import { Queries } from "../test/queries";

vi.mock("../voice/voiceStore", () => ({
  useVoiceStore: () => ({ rosters: {}, fetchRoster: vi.fn() }),
}));
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me" }) }),
}));

it.each([
  ["the owner", ownerView, { leave: false, settings: true }],
  ["an admin", adminView, { leave: true, settings: true }],
  ["a member", memberView, { leave: true, settings: false }],
])("offers %s what they may do", (_, view, offered) => {
  seedGuilds([guildFixture(view)]);
  render(
    <MemoryRouter initialEntries={["/guild/g"]}>
      <Routes>
        <Route path="/guild/:guildId" element={<GuildChannelsBar />} />
      </Routes>
    </MemoryRouter>,
    { wrapper: Queries }
  );
  expect(screen.queryByText(/Leave guild/) !== null).toBe(offered.leave);
  expect(screen.queryByLabelText("Guild settings") !== null).toBe(offered.settings);
});
