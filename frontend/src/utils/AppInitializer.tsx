import { useEffect } from "react";
import { useChannelStore } from "../shared/channelStore";
import { useGuildInvites, useGuilds } from "../guild/queries";
import { useUserStore } from "../shared/userStore";
import {
  useFriends,
  useIncomingRequests,
  useOutgoingRequests,
} from "../friends/queries";
import { useAuth } from "../auth/AuthContext";
import { distrustCache } from "../shared/queryClient";
import { useReadStore } from "../shared/readStore";
import { waitForSnapshot } from "../shared/snapshot";

export default function AppInitializer() {
  // First, so it runs before any list below or on the page is subscribed to
  useEffect(() => void distrustCache(), []);

  const { participants, fetchUserChannels, fetchDMChannelParticipants } =
    useChannelStore();
  const { fetchUsers, mergeUsers } = useUserStore();
  // Mounted for the whole session, so these stay loaded on every page
  const { data: friends } = useFriends();
  const { data: friendRequests } = useIncomingRequests();
  const { data: outgoingRequests } = useOutgoingRequests();
  useGuilds();
  useGuildInvites();

  const selfId = useAuth().getCurrentUser()?.id;
  const { setSelfId, fetchReadStates } = useReadStore();

  useEffect(() => {
    setSelfId(selfId ?? null);
  }, [selfId, setSelfId]);

  // Yourself, in the same store as everyone else, so your own avatar renders
  // wherever your id does. The auth cookie carries an id and a name, not a
  // picture.
  useEffect(() => {
    if (selfId) void fetchUsers([selfId]);
  }, [selfId, fetchUsers]);

  useEffect(() => {
    // The gateway's first frame carries these. rest_api answers when it does
    // not: the socket was refused, is slow, or had no snapshot to send.
    let unmounted = false;
    const loadConversations = async () => {
      const applied = await waitForSnapshot();
      // Signed out while waiting: these would fail, and mark the next
      // account's list as broken
      if (applied || unmounted) return;
      await Promise.all([fetchUserChannels(), fetchReadStates()]);
      await fetchDMChannelParticipants();
    };

    loadConversations().catch((error) =>
      console.error("Failed to load conversations:", error)
    );
    return () => {
      unmounted = true;
    };
  }, [fetchUserChannels, fetchDMChannelParticipants, fetchReadStates]);

  // The friends endpoint already returns usernames; seed the user store with
  // them so friend rows never flash "Loading...".
  useEffect(() => {
    if (friends) mergeUsers(friends);
  }, [friends, mergeUsers]);

  // Everyone else we only know by id has to be looked up in bulk.
  useEffect(() => {
    const users_to_load = Array.from(
      new Set([
        ...Object.values(participants).flat(),
        ...(friendRequests ?? []).map((friendRequest) => friendRequest.from_user_id),
        ...(outgoingRequests ?? []).map((friendRequest) => friendRequest.to_user_id),
      ])
    );
    if (users_to_load.length > 0) {
      fetchUsers(users_to_load);
    }
  }, [participants, fetchUsers, friendRequests, outgoingRequests]);

  return null; // This component doesn't render anything
}
