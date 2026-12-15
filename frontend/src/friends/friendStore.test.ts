import { beforeEach, expect, it, vi } from "vitest";
import { notify } from "../test/notify";
import { useFriendStore } from "./friendStore";
import { useUserStore } from "../shared/userStore";

const api = vi.hoisted(() => ({
  getFriends: vi.fn(),
  getUserFriendRequests: vi.fn(),
  getOutgoingFriendRequests: vi.fn(),
}));
vi.mock("./apiClient", () => api);
vi.mock("../shared/userApiClient", () => ({ getUsers: vi.fn() }));

beforeEach(() => {
  vi.resetAllMocks();
  useFriendStore.getState().reset();
  useUserStore.getState().clearUsers();
});

it("refreshes friends and both directions of requests on friends_changed", async () => {
  const friends = [{ id: "1", username: "Sam" }];
  const incoming = [{ id: "in", from_user_id: "2", to_user_id: "me", created_at: "today" }];
  const outgoing = [{ id: "out", from_user_id: "me", to_user_id: "3", created_at: "today" }];
  api.getFriends.mockResolvedValue(friends);
  api.getUserFriendRequests.mockResolvedValue({ data: incoming });
  api.getOutgoingFriendRequests.mockResolvedValue(outgoing);

  notify({ action: "friends_changed" });
  await vi.waitFor(() => expect(useFriendStore.getState()).toMatchObject({
    friends, friendRequests: incoming, outgoingRequests: outgoing, friendsStatus: "ready",
  }));
});

it("ignores unrelated notifications", () => {
  notify({ action: "guild_updated" });
  for (const request of Object.values(api)) expect(request).not.toHaveBeenCalled();
});
