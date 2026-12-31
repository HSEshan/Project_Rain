import { create } from "zustand";
import type { ChannelMember } from "../shared/types";
import { getChannelMembers } from "../shared/channelApiClient";
import { eventBus } from "../realtime/EventBus";
import { onResync } from "../shared/resync";
import { EventAction, EventType, type EventPayload } from "../realtime/eventType";

/**
 * Rosters for group DMs, keyed by channel.
 *
 * Separate from `useParticipants` (`channelQueries.ts`) on purpose: that map holds ids and
 * deliberately leaves the current user out, because it exists to title a DM
 * ("alice, bob"). A group's member panel has to show everyone, with usernames
 * and who owns the room, so it reads the real roster endpoint.
 */
interface GroupDMStore {
  members: Record<string, ChannelMember[]>;
  loading: Record<string, boolean>;

  getMembers: (channelId: string) => ChannelMember[];
  setMembers: (channelId: string, members: ChannelMember[]) => void;
  fetchMembers: (channelId: string) => Promise<void>;
  forget: (channelId: string) => void;
  reset: () => void;
}

/** Groups that changed while their roster was being read: that answer may be too old. */
const changed = new Set<string>();
let session = 0;

export const useGroupDMStore = create<GroupDMStore>((set, get) => ({
  members: {},
  loading: {},

  getMembers: (channelId) => get().members[channelId] ?? [],

  setMembers: (channelId, members) =>
    set((state) => ({ members: { ...state.members, [channelId]: members } })),

  fetchMembers: async (channelId) => {
    if (get().loading[channelId]) return;
    const mine = session;
    set((state) => ({ loading: { ...state.loading, [channelId]: true } }));
    try {
      do {
        changed.delete(channelId);
        try {
          const members = await getChannelMembers(channelId);
          if (mine === session && !changed.has(channelId)) get().setMembers(channelId, members);
        } catch (error) {
          console.error("Failed to fetch group members", error);
        }
      } while (mine === session && changed.has(channelId));
    } finally {
      if (mine === session) set((state) => ({ loading: { ...state.loading, [channelId]: false } }));
    }
  },

  forget: (channelId) =>
    set((state) => {
      const members = { ...state.members };
      delete members[channelId];
      return { members };
    }),

  reset: () => {
    session++;
    changed.clear();
    set({ members: {}, loading: {} });
  },
}));

function refetch(channelId: string) {
  if (useGroupDMStore.getState().loading[channelId]) changed.add(channelId);
  else void useGroupDMStore.getState().fetchMembers(channelId);
}

/**
 * Someone joined, left or renamed a group we are in. The event carries the
 * channel, not the new roster: re-reading it is one request and is right even
 * when two changes land at once, which patching a local array is not.
 */
eventBus.on(EventType.NOTIFICATION, (event: EventPayload) => {
  const metadata = event.metadata as
    | { action?: string; channel_id?: string }
    | undefined;
  if (metadata?.action !== EventAction.GROUP_DM_UPDATED) return;
  if (!metadata.channel_id) return;
  // Only for groups already on screen. Fetching a roster nobody is looking at
  // would be a request per event for every group the user is in.
  const { members, loading } = useGroupDMStore.getState();
  if (!members[metadata.channel_id] && !loading[metadata.channel_id]) return;
  refetch(metadata.channel_id);
});

// Roster changes that happened while the socket was down arrive as nothing at
// all, so a reconnect has to re-read every roster being shown.
onResync(() => {
  Object.keys(useGroupDMStore.getState().members).forEach(refetch);
});
