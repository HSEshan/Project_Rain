import { create } from "zustand";
import {
  getUserFriendRequests,
  getOutgoingFriendRequests,
  getFriends,
} from "./apiClient";
import type { User } from "../shared/userStore";
import { eventBus } from "../utils/EventBus";
import { onResync } from "../shared/resync";
import {
  EventAction,
  EventType,
  eventTargetId,
  type EventPayload,
} from "../utils/eventType";
import { useUserStore } from "../shared/userStore";

export interface FriendRequest {
  id: string;
  from_user_id: string;
  to_user_id: string;
  created_at: string;
}

type LoadStatus = "loading" | "ready" | "error";

export interface FriendStore {
  friends: User[];
  friendRequests: FriendRequest[]; // incoming
  outgoingRequests: FriendRequest[];
  /** Until `ready`, an empty friends list means "not known yet". */
  friendsStatus: LoadStatus;
  incomingStatus: LoadStatus;
  outgoingStatus: LoadStatus;

  setFriendRequests: (friendRequests: FriendRequest[]) => void;
  addFriendRequest: (friendRequest: FriendRequest) => void;
  removeFriendRequest: (id: string) => void;

  isModalOpen: boolean;
  setIsModalOpen: (isModalOpen: boolean) => void;

  fetchFriends: () => Promise<void>;
  fetchFriendRequests: () => Promise<void>;
  fetchOutgoingRequests: () => Promise<void>;
  reset: () => void;
}

let friendsRead = 0;
let incomingRead = 0;
let outgoingRead = 0;

export const useFriendStore = create<FriendStore>((set, get) => ({
  friends: [],
  friendRequests: [],
  outgoingRequests: [],
  friendsStatus: "loading",
  incomingStatus: "loading",
  outgoingStatus: "loading",

  setFriendRequests: (friendRequests) => set({ friendRequests }),
  addFriendRequest: (friendRequest) =>
    set((state) =>
      state.friendRequests.some((r) => r.id === friendRequest.id)
        ? state
        : { friendRequests: [...state.friendRequests, friendRequest] }
    ),
  removeFriendRequest: (id) =>
    set((state) => ({
      friendRequests: state.friendRequests.filter(
        (friendRequest) => friendRequest.id !== id
      ),
    })),

  isModalOpen: false,
  setIsModalOpen: (isModalOpen) => set({ isModalOpen }),

  fetchFriends: async () => {
    const read = ++friendsRead;
    try {
      const friends = await getFriends();
      if (read === friendsRead) set({ friends, friendsStatus: "ready" });
    } catch (error) {
      if (read !== friendsRead) return;
      console.error("Failed to fetch friends:", error);
      if (get().friendsStatus !== "ready") set({ friendsStatus: "error" });
    }
  },
  fetchFriendRequests: async () => {
    const read = ++incomingRead;
    try {
      // A live addition or removal can race even the initial snapshot.
      let before;
      let friendRequests;
      do {
        before = get().friendRequests;
        friendRequests = (await getUserFriendRequests()).data;
        if (read !== incomingRead) return;
      } while (before !== get().friendRequests);
      set({ friendRequests, incomingStatus: "ready" });
    } catch (error) {
      if (read !== incomingRead) return;
      console.error("Failed to fetch incoming friend requests:", error);
      set({ incomingStatus: "error" });
    }
  },
  fetchOutgoingRequests: async () => {
    const read = ++outgoingRead;
    try {
      const outgoingRequests = await getOutgoingFriendRequests();
      if (read === outgoingRead) set({ outgoingRequests, outgoingStatus: "ready" });
    } catch (error) {
      if (read !== outgoingRead) return;
      console.error("Failed to fetch outgoing friend requests:", error);
      set({ outgoingStatus: "error" });
    }
  },

  reset: () => {
    friendsRead++;
    incomingRead++;
    outgoingRead++;
    set({
      friends: [],
      friendRequests: [],
      outgoingRequests: [],
      friendsStatus: "loading",
      incomingStatus: "loading",
      outgoingStatus: "loading",
      isModalOpen: false,
    });
  },
}));

// A friend request arriving over the websocket should show up without a reload.
eventBus.on(EventType.FRIEND_REQUEST, (event: EventPayload) => {
  const metadata = event.metadata as
    | { request_id?: string; from_username?: string }
    | undefined;
  if (!metadata?.request_id) return;

  useFriendStore.getState().addFriendRequest({
    id: metadata.request_id,
    from_user_id: event.sender_id,
    to_user_id: eventTargetId(event),
    created_at: event.timestamp,
  });

  if (metadata.from_username) {
    useUserStore
      .getState()
      .mergeUsers([{ id: event.sender_id, username: metadata.from_username }]);
  }
});

// The other side accepting is the only way a sent request disappears without
// this tab doing anything, so refresh both lists when it happens.
eventBus.on(EventType.NOTIFICATION, (event: EventPayload) => {
  const metadata = event.metadata as
    | { action?: string; friend_id?: string; friend_username?: string }
    | undefined;
  if (metadata?.action !== "friend_request_accepted") return;

  if (metadata.friend_id && metadata.friend_username) {
    useUserStore
      .getState()
      .mergeUsers([
        { id: metadata.friend_id, username: metadata.friend_username },
      ]);
  }
  useFriendStore.getState().fetchFriends();
  useFriendStore.getState().fetchOutgoingRequests();
});

// A request this user sent, accepted or declined in another tab, or one they
// sent that was declined. Carries nothing, so every list is read again.
eventBus.on(EventType.NOTIFICATION, (event: EventPayload) => {
  if (event.metadata?.action !== EventAction.FRIENDS_CHANGED) return;
  const store = useFriendStore.getState();
  void store.fetchFriends();
  void store.fetchFriendRequests();
  void store.fetchOutgoingRequests();
});

onResync(() => {
  const store = useFriendStore.getState();
  void store.fetchFriends();
  void store.fetchFriendRequests();
  void store.fetchOutgoingRequests();
});
