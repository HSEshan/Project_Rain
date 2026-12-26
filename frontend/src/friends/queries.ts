import { useQuery } from "@tanstack/react-query";
import {
  getFriends,
  getOutgoingFriendRequests,
  getUserFriendRequests,
} from "./apiClient";
import { queryClient, readAgain } from "../shared/queryClient";
import { onResync } from "../shared/resync";
import { useUserStore } from "../shared/userStore";
import { eventBus } from "../utils/EventBus";
import { EventAction, EventType, type EventPayload } from "../utils/eventType";

export interface FriendRequest {
  id: string;
  from_user_id: string;
  to_user_id: string;
  created_at: string;
}

const ALL = ["friends"];
const INCOMING = [...ALL, "incoming"];

export const useFriends = () =>
  useQuery({ queryKey: [...ALL, "list"], queryFn: getFriends });

export const useIncomingRequests = () =>
  useQuery({ queryKey: INCOMING, queryFn: getUserFriendRequests });

export const useOutgoingRequests = () =>
  useQuery({ queryKey: [...ALL, "outgoing"], queryFn: getOutgoingFriendRequests });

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

onResync(() => void readFriendsAgain());
