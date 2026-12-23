import { act, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { useGuildStore } from "./guildStore";
import GuildSettingsModal from "./GuildSettingsModal";
import type { Guild } from "./types";

vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me" }) }),
}));
const lift = vi.fn();
vi.mock("./apiClient", () => ({
  getGuildBans: async () => [{ user_id: "x", username: "banned", created_at: "" }],
  deleteGuildBan: () => lift(),
}));

it("lifts a ban once however often the button is pressed", async () => {
  lift.mockReturnValue(new Promise(() => {}));
  const guild = { id: "g", name: "G", description: "", owner_id: "me" } as Guild;
  useGuildStore.setState({ guilds: [guild], settingsModalGuildId: "g" });
  await act(async () => {
    render(<MemoryRouter><GuildSettingsModal /></MemoryRouter>);
  });
  fireEvent.click(screen.getByText("Lift ban"));
  fireEvent.click(screen.getByText("Lift ban"));
  expect(lift).toHaveBeenCalledTimes(1);
});
