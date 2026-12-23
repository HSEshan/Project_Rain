import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import GuildInviteInboxModal from "./GuildInviteInboxModal";
import { useGuildStore } from "./guildStore";

vi.mock("./apiClient", () => ({
  getMyGuildInvites: vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue([]),
}));

it("shows the empty inbox only after a successful retry", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const store = useGuildStore.getState();
  store.setInviteInboxOpen(true);
  await store.fetchInvites();
  render(<MemoryRouter><GuildInviteInboxModal /></MemoryRouter>);
  expect(screen.queryByText("No pending guild invitations.")).toBeNull();
  fireEvent.click(screen.getByText("Try again"));
  expect(await screen.findByText("No pending guild invitations.")).toBeDefined();
});
