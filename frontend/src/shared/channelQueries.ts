import { useQuery } from "@tanstack/react-query";
import { getChannelParticipants, getUserChannels } from "./channelApiClient";
import { queryClient, readAgain } from "./queryClient";
import { onResync } from "./resync";
import { onSnapshot } from "./snapshot";
import { ChannelType, DIRECT_CHANNEL_TYPES, type Channel } from "./types";
import { eventBus } from "../utils/EventBus";
import { EventAction, EventType, type EventPayload } from "../utils/eventType";

/**
 * Every channel you are in and the other people in each DM and group. One
 * query, so a DM never shows without the names that title it, and a failed read
 * leaves both as they were.
 *
 * The gateway sends the same thing in its first frame (`snapshot.ts`), so
 * reading it from rest_api is the fallback. Only `useLoadChannels` may start a
 * read by being on screen; the other hooks show what is there.
 */
export interface ChannelLists {
  channels: Channel[];
  /** channelId -> the other people in it. DMs and groups only. */
  participants: Record<string, string[]>;
}

export const channelsKey = ["channels"];

export const isDirect = (channel: Channel) =>
  DIRECT_CHANNEL_TYPES.includes(channel.type);

async function readChannels(): Promise<ChannelLists> {
  const channels = await getUserChannels();
  const direct = channels.filter(isDirect).map((channel) => channel.id);
  return {
    channels,
    participants: direct.length ? await getChannelParticipants(direct) : {},
  };
}

const query = { queryKey: channelsKey, queryFn: readChannels };

/** For `AppInitializer`, which knows when to stop waiting for the snapshot. */
export const useLoadChannels = (enabled: boolean) =>
  useQuery({ ...query, enabled });

const channelsOf = (lists: ChannelLists) => lists.channels;

/**
 * Until `data` is there, "no channels" means "not known yet".
 * Ask `data`, not `isSuccess`: a failed refresh clears that and keeps the list.
 */
export const useChannels = () =>
  useQuery({ ...query, enabled: false, select: channelsOf });

/** One channel. Renders again only when that channel changes. */
export const useChannel = (channelId: string | null | undefined) =>
  useQuery({
    ...query,
    enabled: false,
    select: ({ channels }) => channels.find((c) => c.id === channelId),
  }).data;

const NOBODY: Record<string, string[]> = {};
const participantsOf = (lists: ChannelLists) => lists.participants;

export const useParticipants = () =>
  useQuery({ ...query, enabled: false, select: participantsOf }).data ?? NOBODY;

/** The two-person DM with someone, never a group they happen to share. */
export const useFindDM = () => {
  const { data: channels } = useChannels();
  const participants = useParticipants();
  return (userId: string): Channel | undefined =>
    channels?.find(
      (channel) =>
        channel.type === ChannelType.DM &&
        participants[channel.id]?.includes(userId)
    );
};

export const readChannelsAgain = () => readAgain(channelsKey);

/** Our own change: show it at once, then ask what is true now. */
function change(update: (lists: ChannelLists) => ChannelLists): Promise<void> {
  queryClient.setQueryData<ChannelLists>(channelsKey, (lists) => lists && update(lists));
  return readChannelsAgain();
}

/** A channel the server just returned, new or changed. */
export const saveChannel = (channel: Channel, participants?: string[]) =>
  change((lists) => ({
    channels: lists.channels.some((c) => c.id === channel.id)
      ? lists.channels.map((c) => (c.id === channel.id ? channel : c))
      : [...lists.channels, channel],
    participants: participants
      ? { ...lists.participants, [channel.id]: participants }
      : lists.participants,
  }));

export const dropChannel = (channelId: string) =>
  change((lists) => ({
    ...lists,
    channels: lists.channels.filter((c) => c.id !== channelId),
  }));

/** Told every time the list becomes known or changes. For code outside React. */
export function onChannels(handler: (channels: Channel[]) => void): () => void {
  return queryClient.getQueryCache().subscribe((event) => {
    if (event.type !== "updated" || event.action.type !== "success") return;
    if (event.query.queryKey[0] !== channelsKey[0]) return;
    handler((event.query.state.data as ChannelLists).channels);
  });
}

eventBus.on(EventType.NOTIFICATION, (event: EventPayload) => {
  const metadata = event.metadata as
    | { channels_changed?: boolean; action?: string }
    | undefined;
  if (
    metadata?.channels_changed ||
    metadata?.action === EventAction.GROUP_DM_UPDATED
  ) {
    void readChannelsAgain();
  }
});

// A change made while the socket was down arrives as nothing at all
onResync((snapshotApplied) => {
  if (!snapshotApplied) void readChannelsAgain();
});

onSnapshot(({ channels, participants }) => {
  queryClient.setQueryData<ChannelLists>(channelsKey, { channels, participants });
  // A read still running was asked for before the snapshot and would undo it.
  // Nothing is lost: a change too late for the snapshot has an event following.
  void queryClient.cancelQueries({ queryKey: channelsKey });
});
