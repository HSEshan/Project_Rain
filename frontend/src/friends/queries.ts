import type { components } from "../generated/api";
import { useQuery } from "@tanstack/react-query";
import {
  getFriends,
  getOutgoingFriendRequests,
  getUserFriendRequests,
} from "./apiClient";
import { queryClient, readAgain, setFromSnapshot } from "../shared/queryClient";
import { onResync } from "../shared/resync";
import { fromSnapshot, onSnapshot } from "../shared/snapshot";
import { useUserStore } from "../shared/userStore";
import { eventBus } from "../utils/EventBus";
import { EventAction, EventType, type EventPayload } from "../utils/eventType";

export type FriendRequest = components["schemas"]["FriendRequestResponse"];

const ALL = ["friends"];
const LIST = [...ALL, "list"];
const INCOMING = [...ALL, "incoming"];
const OUTGOING = [...ALL, "outgoing"];

export const useFriends = () =>
  useQuery({
    queryKey: LIST,
    queryFn: fromSnapshot((lists) => lists.friends, getFriends),
  });

export const useIncomingRequests = () =>
  useQuery({
    queryKey: INCOMING,
    queryFn: fromSnapshot((lists) => lists.incoming_requests, getUserFriendRequests),
  });

export const useOutgoingRequests = () =>
  useQuery({
    queryKey: OUTGOING,
    queryFn: fromSnapshot((lists) => lists.outgoing_requests, getOutgoingFriendRequests),
  });

export const readFriendsAgain = () => readAgain(ALL);

/** Answered here: take it off the list at once, then ask what is true now. */
export function requestAnswered(id: string): Promise<void> {
  queryClient.setQueryData<FriendRequest[]>(INCOMING, (requests) =>
    requests?.filter((request) => request.id !== id)
  );
  return readFriendsAgain();
}

eventBus.on(EventType.FRIEND_REQUEST, (event: EventPayload) => {
  // The request itself carries only an id; the name saves looking it up.
  const username = event.metadata?.from_username;
  if (typeof username === "string") {
    useUserStore.getState().mergeUsers([{ id: event.sender_id, username }]);
  }
  void readAgain(INCOMING);
});

// Accepted by the other side, or answered or sent in another of our tabs.
eventBus.on(EventType.NOTIFICATION, (event: EventPayload) => {
  const action = event.metadata?.action;
  if (
    action === EventAction.FRIEND_REQUEST_ACCEPTED ||
    action === EventAction.FRIENDS_CHANGED
  ) {
    void readFriendsAgain();
  }
});

onResync((snapshotApplied) => {
  if (!snapshotApplied) void readFriendsAgain();
});

onSnapshot(({ lists }) => {
  if (!lists) return void readFriendsAgain();
  setFromSnapshot(LIST, lists.friends);
  setFromSnapshot(INCOMING, lists.incoming_requests);
  setFromSnapshot(OUTGOING, lists.outgoing_requests);
});
