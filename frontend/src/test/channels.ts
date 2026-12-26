import { channelsKey, type ChannelLists } from "../shared/channelQueries";
import { queryClient } from "../shared/queryClient";
import type { Channel } from "../shared/types";

/** The channel list as if just read. */
export const seedChannels = (
  channels: Channel[],
  participants: ChannelLists["participants"] = {}
) => queryClient.setQueryData<ChannelLists>(channelsKey, { channels, participants });

export const channelLists = () =>
  queryClient.getQueryData<ChannelLists>(channelsKey);
