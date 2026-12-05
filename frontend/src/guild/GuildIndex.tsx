import { Navigate, useParams } from "react-router-dom";
import { useChannelStore } from "../shared/channelStore";
import { ChannelType } from "../shared/types";
import { useIsDesktop } from "../shared/useMediaQuery";
import EmptyState from "../shared/EmptyState";
import { lastChannelOf } from "./lastChannel";

/**
 * /guild/:guildId with no channel. On a desktop, go straight to the channel you
 * were last in, else the first text channel: an empty pane here only ever
 * costs a second click. Below lg the channel list is the page itself, which is
 * the right thing to show on a phone, so nothing is redirected there.
 */
export default function GuildIndex() {
  const { guildId } = useParams<{ guildId: string }>();
  const isDesktop = useIsDesktop();
  const channelsStatus = useChannelStore((state) => state.channelsStatus);
  const channels = useChannelStore((state) => state.channels);

  const textChannels = Object.values(channels).filter(
    (c) => c.guild_id === guildId && c.type === ChannelType.GUILD_TEXT
  );
  const remembered = guildId ? lastChannelOf(guildId) : undefined;
  const target =
    textChannels.find((c) => c.id === remembered) ?? textChannels[0];

  if (isDesktop && guildId && target) {
    return <Navigate to={`/guild/${guildId}/channel/${target.id}`} replace />;
  }

  return (
    <div className="hidden min-w-0 flex-1 flex-col lg:flex">
      {channelsStatus === "ready" && (
        <EmptyState
          title="No text channels"
          hint="Pick a voice channel on the left, or ask an admin to add a text channel."
        />
      )}
    </div>
  );
}
