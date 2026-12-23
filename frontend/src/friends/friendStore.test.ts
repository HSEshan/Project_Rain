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

const store = useFriendStore.getState;
const request = { id: "r", from_user_id: "2", to_user_id: "me", created_at: "today" };

it("ignores stale friends and request lists that arrive last", async () => {
  let finish!: () => void;
  const slow = new Promise<void>(resolve => { finish = resolve; });
  api.getFriends.mockReturnValueOnce(slow.then(() => [])).mockResolvedValue([{ id: "2" }]);
  api.getUserFriendRequests.mockReturnValueOnce(slow.then(() => ({ data: [] })))
    .mockResolvedValue({ data: [request] });
  api.getOutgoingFriendRequests.mockReturnValueOnce(slow.then(() => [request])).mockResolvedValue([]);
  const load = () => Promise.all([
    store().fetchFriends(), store().fetchFriendRequests(), store().fetchOutgoingRequests(),
  ]);
  const pending = load();
  await load();
  finish();
  await pending;
  expect(store()).toMatchObject({
    friends: [{ id: "2" }], friendRequests: [request], outgoingRequests: [],
  });
});

it("preserves live incoming changes during the initial request load", async () => {
  const other = { ...request, id: "other" };
  api.getUserFriendRequests.mockResolvedValueOnce({ data: [other] })
    .mockResolvedValue({ data: [request] });
  const pending = store().fetchFriendRequests();
  store().addFriendRequest(request);
  store().removeFriendRequest(other.id);
  await pending;
  expect(store().friendRequests).toEqual([request]);
});

it("does not repopulate friends or requests after reset", async () => {
  api.getFriends.mockResolvedValue([{ id: "2" }]);
  api.getUserFriendRequests.mockResolvedValue({ data: [request] });
  api.getOutgoingFriendRequests.mockResolvedValue([request]);
  const pending = [store().fetchFriends(), store().fetchFriendRequests(), store().fetchOutgoingRequests()];
  store().reset();
  await Promise.all(pending);
  expect(store()).toMatchObject({
    friendsStatus: "loading", friends: [], friendRequests: [], outgoingRequests: [],
  });
});

it("uses an older good answer when the newer request failed", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  let finish!: () => void;
  const slow = new Promise<void>(resolve => { finish = resolve; });
  api.getFriends.mockReturnValueOnce(slow.then(() => [{ id: "2" }])).mockRejectedValue(new Error("offline"));
  api.getUserFriendRequests.mockReturnValueOnce(slow.then(() => ({ data: [request] })))
    .mockRejectedValue(new Error("offline"));
  api.getOutgoingFriendRequests.mockReturnValueOnce(slow.then(() => [request])).mockRejectedValue(new Error("offline"));
  const load = () => Promise.all([
    store().fetchFriends(), store().fetchFriendRequests(), store().fetchOutgoingRequests(),
  ]);
  const pending = load();
  await load();
  finish();
  await pending;
  expect(store()).toMatchObject({
    friends: [{ id: "2" }], friendRequests: [request], outgoingRequests: [request],
    friendsStatus: "ready", incomingStatus: "ready", outgoingStatus: "ready",
  });
});
