import { act, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { channelsKey } from "../shared/channelQueries";
import { queryClient } from "../shared/queryClient";
import { seedChannels } from "../test/channels";
import { seedGuilds } from "../test/guild";
import { Queries } from "../test/queries";
import AppInitializer from "../utils/AppInitializer";
import { snapshotUnavailable } from "../shared/snapshot";
import HomePage from "./HomePage";

vi.mock("../utils/WebsocketProvider", () => ({ useWebSocket: () => ({ isConnected: true }) }));
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me", username: "me" }) }),
}));

const api = vi.hoisted(() => ({ get: vi.fn<(url: string) => Promise<unknown>>(async () => { throw new Error("offline"); }) }));
vi.mock("../utils/apiClientBase", () => ({ default: api }));

it("says all caught up only once the conversations are known", async () => {
  render(<MemoryRouter><AppInitializer /><HomePage /></MemoryRouter>, { wrapper: Queries });
  expect(screen.queryByText("All caught up.")).toBeNull();
  act(snapshotUnavailable);
  expect(await screen.findByText("Couldn't load your conversations.")).toBeTruthy();
});

it("still knows an empty list after a refresh of it fails", async () => {
  seedChannels([]);
  seedGuilds([]);
  render(<MemoryRouter><AppInitializer /><HomePage /></MemoryRouter>, { wrapper: Queries });
  act(snapshotUnavailable);
  await waitFor(() =>
    expect(queryClient.getQueryState(channelsKey)?.status).toBe("error")
  );
  await waitFor(() => expect(api.get).toHaveBeenCalledWith("/guilds/me"));
  expect(screen.getByText("Nothing here yet.")).toBeTruthy();
});
