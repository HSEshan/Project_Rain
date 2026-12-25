import { fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import { Queries } from "../test/queries";
import FriendsPage from "./FriendsPage";

const api = vi.hoisted(() => ({
  getFriends: vi.fn(),
  getUserFriendRequests: vi.fn(),
  getOutgoingFriendRequests: vi.fn(),
}));
vi.mock("./apiClient", () => api);
vi.mock("../shared/ViewHeader", () => ({ default: () => null }));

it.each(["all", "incoming", "sent"])("shows a failed %s load instead of an empty list, and can retry", async (tab) => {
  for (const read of Object.values(api)) read.mockReset().mockRejectedValue(new Error("offline"));
  render(
    <MemoryRouter initialEntries={["/dm?tab=" + tab]}>
      <FriendsPage />
    </MemoryRouter>,
    { wrapper: Queries }
  );
  const retry = await screen.findByText("Try again");
  const empty = /Nothing pending|No incoming requests|No friends yet/;
  expect(screen.queryByText(empty)).toBeNull();
  for (const read of Object.values(api)) read.mockResolvedValue([]);
  fireEvent.click(retry);
  expect(await screen.findByText(empty)).toBeDefined();
});
