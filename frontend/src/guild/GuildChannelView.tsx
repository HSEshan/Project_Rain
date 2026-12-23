import { useEffect } from "react";
import { useParams } from "react-router-dom";
import { FiHash, FiUsers } from "react-icons/fi";
import { useChannelStore } from "../shared/channelStore";
import { useUiStore } from "../shared/uiStore";
import { ChannelType } from "../shared/types";
import { MessageView } from "../messages/MessageView";
import VoiceChannelView from "../voice/VoiceChannelView";
import EmptyState from "../shared/EmptyState";
import GuildMembersBar from "./GuildMembersBar";
import { rememberChannel } from "./lastChannel";

/** Opens the members drawer below `xl`, where the column does not fit. */
function MembersToggle() {
  const setMembersOpen = useUiStore((state) => state.setMembersOpen);
  return (
    <button
      onClick={() => setMembersOpen(true)}
      aria-label="Show members"
      className="rounded-lg p-2 text-ink-300 transition-colors hover:bg-white/5 hover:text-white xl:hidden"
    >
      <FiUsers size={17} />
    </button>
  );
}

/**
 * Route element for /guild/:guildId/channel/:channelId.
 * Text channels reuse the DM chat surface; voice channels connect to the
 * LiveKit SFU (see AGENTS.md — no mesh WebRTC).
 */
export default function GuildChannelView() {
  const { guildId, channelId } = useParams<{
    guildId: string;
    channelId: string;
  }>();
  const { getChannel } = useChannelStore();
  const channelsStatus = useChannelStore((state) => state.channelsStatus);
  const channel = channelId ? getChannel(channelId) : undefined;
  const isText = channel?.type === ChannelType.GUILD_TEXT;

  // Text channels only: reopening a guild should land in a conversation, not
  // join you to a voice room.
  useEffect(() => {
    if (guildId && channelId && isText) rememberChannel(guildId, channelId);
  }, [guildId, channelId, isText]);

  // The members drawer belongs to the channel it was opened over. Left open, it
  // was still covering the page on the way back to a guild.
  const setMembersOpen = useUiStore((state) => state.setMembersOpen);
  useEffect(() => () => setMembersOpen(false), [channelId, setMembersOpen]);

  if (!guildId || !channelId) return null;

  // Not "not found" while the channel list is still on its way
  if (!channel && channelsStatus !== "ready") {
    return <div className="flex min-w-0 flex-1 flex-col" />;
  }

  if (!channel) {
    return (
      <div className="flex min-w-0 flex-1 flex-col">
        <EmptyState
          title="Channel not found"
          hint="It may have been deleted, or you are not a member of it."
        />
      </div>
    );
  }

  if (channel.type === ChannelType.GUILD_VOICE) {
    return (
      <div className="flex min-w-0 flex-1">
        <VoiceChannelView channel={channel} actions={<MembersToggle />} />
        <GuildMembersBar guildId={guildId} />
      </div>
    );
  }

  return (
    <div className="flex min-w-0 flex-1">
      <MessageView
        channelId={channelId}
        title={channel.name ?? "channel"}
        icon={<FiHash size={16} />}
        subtitle={channel.description || undefined}
        actions={<MembersToggle />}
      />
      <GuildMembersBar guildId={guildId} />
    </div>
  );
}
