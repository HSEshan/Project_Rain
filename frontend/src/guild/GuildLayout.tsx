import { Navigate, Outlet, useParams } from "react-router-dom";
import GuildChannelsBar from "./GuildChannelsBar";
import { useGuildMembers, useGuilds } from "./queries";

/** Layout for /guild/:guildId — channel list plus the selected channel. */
export function GuildLayout() {
  const { guildId } = useParams<{ guildId: string }>();
  const { data: guilds, isFetching } = useGuilds();
  const inGuild = guilds?.some((guild) => guild.id === guildId);

  // Here rather than in the members panel, which only exists with a channel
  // open: deleting messages needs to know who you outrank.
  useGuildMembers(inGuild ? guildId : undefined);

  // Deleted under you, or you were removed. Without this the page stays up as
  // an empty shell of a guild that is no longer yours. Not while the list is
  // being read: you may have just joined.
  if (guilds && !inGuild && !isFetching) return <Navigate to="/guild" replace />;

  return (
    <div className="flex min-w-0 flex-1">
      <GuildChannelsBar key={guildId} />
      <Outlet />
    </div>
  );
}
