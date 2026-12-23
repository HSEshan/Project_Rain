import { render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { expect, it, vi } from "vitest";
import FriendsPage from "./FriendsPage";
import { useFriendStore } from "./friendStore";

vi.mock("./apiClient", () => ({
  getUserFriendRequests: vi.fn().mockRejectedValue(new Error("offline")),
  getOutgoingFriendRequests: vi.fn().mockRejectedValue(new Error("offline")),
}));

it.each(["incoming", "sent"])("shows a failed %s load instead of an empty list", async tab => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const store = useFriendStore.getState();
  store.reset();
  await Promise.allSettled([store.fetchFriendRequests(), store.fetchOutgoingRequests()]);
  render(
    <MemoryRouter initialEntries={["/dm?tab=" + tab]}>
      <FriendsPage />
    </MemoryRouter>
  );
  expect(screen.getByRole("alert").textContent).toContain("Could not load");
  expect(screen.queryByText(/Nothing pending|No incoming requests/)).toBeNull();
});

vi.mock("../shared/ViewHeader", () => ({ default: () => null }));
