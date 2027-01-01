import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, expect, it, vi } from "vitest";
import { emitResync } from "../shared/resync";
import { resetAllStores } from "../shared/resetStores";
import { useUserStore } from "../shared/userStore";
import { getUsers } from "../shared/userApiClient";
import { notify } from "../test/notify";
import { Queries } from "../test/queries";
import { eventBus } from "../realtime/EventBus";
import { EventType, TargetType } from "../realtime/eventType";
import {
  requestAnswered,
  useFriends,
  useIncomingRequests,
  useOutgoingRequests,
} from "./queries";

const api = vi.hoisted(() => ({
  getFriends: vi.fn(),
  getUserFriendRequests: vi.fn(),
  getOutgoingFriendRequests: vi.fn(),
}));
vi.mock("./apiClient", () => api);
vi.mock("../shared/userApiClient", () => ({ getUsers: vi.fn() }));

it("ignores a user lookup from the previous account after reset", async () => {
  vi.mocked(getUsers).mockResolvedValueOnce([{ ...sam, avatar_url: null }]);
  const pending = useUserStore.getState().fetchUsers([sam.id]);
  resetAllStores();
  await pending;
  expect(useUserStore.getState().users).toEqual({});
});

const sam = { id: "1", username: "Sam" };
const request = { id: "r", from_user_id: "2", to_user_id: "me", created_at: "today" };
const other = { ...request, id: "other" };

/** The three lists as a component sees them. */
const show = () =>
  renderHook(
    () => ({
      friends: useFriends().data,
      incoming: useIncomingRequests().data,
      outgoing: useOutgoingRequests().data,
    }),
    { wrapper: Queries }
  ).result;

/** An answer that arrives when the test says so. */
function late<T>(value: T) {
  let arrive!: () => void;
  const answer = new Promise<T>((resolve) => { arrive = () => resolve(value); });
  // Lists reach the screen a timer later, so an assertion waits past that
  const arrived = () =>
    act(async () => {
      arrive();
      await new Promise((resolve) => setTimeout(resolve, 10));
    });
  return { answer, arrived };
}

const friendRequestArrives = () =>
  eventBus.emit({
    event_id: "e", event_type: EventType.FRIEND_REQUEST, sender_id: "2",
    target_type: TargetType.USER, target_id: "me", text: "", timestamp: "today",
    metadata: { request_id: "r", from_username: "Alex" },
  });

beforeEach(() => {
  vi.resetAllMocks();
  resetAllStores();
  api.getFriends.mockResolvedValue([]);
  api.getUserFriendRequests.mockResolvedValue([]);
  api.getOutgoingFriendRequests.mockResolvedValue([]);
});

it.each([
  ["friends_changed", () => notify({ action: "friends_changed" })],
  ["friend_request_accepted", () => notify({ action: "friend_request_accepted" })],
  ["a reconnect", () => emitResync()],
])("reads all three lists again on %s", async (_, change) => {
  const lists = show();
  await waitFor(() => expect(lists.current.outgoing).toEqual([]));
  api.getFriends.mockResolvedValue([sam]);
  api.getUserFriendRequests.mockResolvedValue([request]);
  api.getOutgoingFriendRequests.mockResolvedValue([other]);
  act(change);
  await waitFor(() =>
    expect(lists.current).toEqual({ friends: [sam], incoming: [request], outgoing: [other] })
  );
});

it("ignores unrelated notifications", async () => {
  const lists = show();
  await waitFor(() => expect(lists.current.friends).toEqual([]));
  await act(async () => notify({ action: "guild_updated" }));
  expect(api.getFriends).toHaveBeenCalledOnce();
});

it("shows a request that arrives, with the sender's name", async () => {
  const lists = show();
  await waitFor(() => expect(lists.current.incoming).toEqual([]));
  api.getUserFriendRequests.mockResolvedValue([request]);
  act(friendRequestArrives);
  await waitFor(() => expect(lists.current.incoming).toEqual([request]));
  expect(useUserStore.getState().getUser("2")?.username).toBe("Alex");
});

it("drops a first load from before a change, even when it arrives last", async () => {
  const old = late([]);
  api.getUserFriendRequests.mockReturnValueOnce(old.answer).mockResolvedValue([request]);
  const lists = show();
  act(friendRequestArrives);
  await waitFor(() => expect(lists.current.incoming).toEqual([request]));
  await old.arrived();
  expect(lists.current.incoming).toEqual([request]);
});

it("takes an answered request off the list before the server is asked again", async () => {
  api.getUserFriendRequests.mockResolvedValueOnce([request, other]);
  const lists = show();
  await waitFor(() => expect(lists.current.incoming).toHaveLength(2));
  const fresh = late([other]);
  api.getUserFriendRequests.mockReturnValue(fresh.answer);
  act(() => void requestAnswered(request.id));
  await waitFor(() => expect(lists.current.incoming).toEqual([other]));
  await fresh.arrived();
  expect(lists.current.incoming).toEqual([other]);
});

it("keeps the list it has when reading it again fails", async () => {
  api.getFriends.mockResolvedValueOnce([sam]).mockRejectedValue(new Error("offline"));
  const lists = show();
  await waitFor(() => expect(lists.current.friends).toEqual([sam]));
  await act(async () => notify({ action: "friends_changed" }));
  await waitFor(() => expect(api.getFriends).toHaveBeenCalledTimes(2));
  expect(lists.current.friends).toEqual([sam]);
});

it("shows the next account nothing from the last one", async () => {
  const previous = late([sam]);
  api.getFriends.mockReturnValueOnce(previous.answer);
  show();
  resetAllStores();
  const next = late([]);
  api.getFriends.mockReturnValue(next.answer);
  const lists = show();
  await previous.arrived();
  expect(lists.current.friends).toBeUndefined();
});
