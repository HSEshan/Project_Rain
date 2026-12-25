import { act, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { Queries } from "../test/queries";
import { useChannelStore } from "../shared/channelStore";
import HomePage from "./HomePage";

vi.mock("../utils/WebsocketProvider", () => ({ useWebSocket: () => ({ isConnected: true }) }));
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me", username: "me" }) }),
}));

it("says all caught up only once the conversations are known", () => {
  render(<MemoryRouter><HomePage /></MemoryRouter>, { wrapper: Queries });
  expect(screen.queryByText("All caught up.")).toBeNull();
  act(() => useChannelStore.setState({ channelsStatus: "error" }));
  expect(screen.getByText("Couldn't load your conversations.")).toBeTruthy();
});
