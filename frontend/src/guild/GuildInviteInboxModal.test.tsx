import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import GuildInviteInboxModal from "./GuildInviteInboxModal";
import { Queries } from "../test/queries";
import { useGuildDialogs } from "./guildDialogs";

vi.mock("./apiClient", () => ({
  getMyGuildInvites: vi.fn().mockRejectedValueOnce(new Error("offline")).mockResolvedValue([]),
}));

it("shows the empty inbox only after a successful retry", async () => {
  const store = useGuildDialogs.getState();
  store.setInviteInboxOpen(true);
  render(<MemoryRouter><GuildInviteInboxModal /></MemoryRouter>, { wrapper: Queries });
  const retry = await screen.findByText("Try again");
  expect(screen.queryByText("No pending guild invitations.")).toBeNull();
  fireEvent.click(retry);
  expect(await screen.findByText("No pending guild invitations.")).toBeDefined();
});
