import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { Queries } from "../test/queries";
import GuildsHome from "./GuildsHome";

vi.mock("./apiClient", () => ({
  getUserGuilds: async () => [],
  getMyGuildInvites: async () => [],
}));
vi.mock("../realtime/WebsocketProvider", () => ({ useWebSocket: () => ({ isConnected: true }) }));

it("names the create button, whose text is hidden on a phone", () => {
  render(<MemoryRouter><GuildsHome /></MemoryRouter>, { wrapper: Queries });
  expect(screen.getByLabelText("Create guild")).toBeTruthy();
});
