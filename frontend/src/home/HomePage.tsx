import { Link, useNavigate } from "react-router-dom";
import {
  FiCompass,
  FiHash,
  FiMail,
  FiPhone,
  FiPlus,
  FiUserPlus,
  FiUsers,
  FiVolume2,
} from "react-icons/fi";
import { useIncomingRequests } from "../friends/queries";
import { useUiStore } from "../shared/uiStore";
import { useGuildDialogs } from "../guild/guildDialogs";
import { useGuildInvites, useGuilds } from "../guild/queries";
import { useChannelStore } from "../shared/channelStore";
import { useUserStore } from "../shared/userStore";
import { useReadStore } from "../shared/readStore";
import { useVoiceStore } from "../voice/voiceStore";
import { useAuth } from "../auth/AuthContext";
import {
  ChannelType,
  DIRECT_CHANNEL_TYPES,
  type Channel,
} from "../shared/types";
import Avatar from "../shared/Avatar";
import Badge from "../shared/Badge";
import { Button } from "../shared/Button";
import Card from "./Card";
import ViewHeader from "../shared/ViewHeader";
import { useTourStore } from "../tour/tourStore";

const RECENT_LIMIT = 6;

function greeting(): string {
  const hour = new Date().getHours();
  if (hour < 5) return "Still up";
  if (hour < 12) return "Good morning";
  if (hour < 18) return "Good afternoon";
  return "Good evening";
}

/** "now", "5m", "3h", "Tue", "12 Nov": as much as a glance needs. */
function sinceLabel(iso: string): string {
  const then = new Date(iso);
  const minutes = Math.round((Date.now() - then.getTime()) / 60000);
  if (minutes < 1) return "now";
  if (minutes < 60) return `${minutes}m`;
  if (minutes < 24 * 60) return `${Math.round(minutes / 60)}h`;
  if (minutes < 6 * 24 * 60)
    return then.toLocaleDateString(undefined, { weekday: "short" });
  return then.toLocaleDateString(undefined, { day: "numeric", month: "short" });
}

function SectionTitle({ children }: { children: React.ReactNode }) {
  return (
    <h2 className="mb-2 mt-9 text-sm font-semibold text-ink-200">{children}</h2>
  );
}

/**
 * Home answers "what needs me": who is calling, who is waiting, and which
 * conversations moved. It used to open on three counts (friends,
 * conversations, guilds) that nobody acts on, above four shortcut cards.
 * The shortcuts are now only the first-run screen, where they are the point.
 */
export default function HomePage() {
  const { data: friendRequests = [] } = useIncomingRequests();
  const openAddFriend = useUiStore((state) => state.setAddFriendOpen);
  const { data: guilds = [], isSuccess: guildsLoaded } = useGuilds();
  const { data: invites = [] } = useGuildInvites();
  const { setModalOpen: openCreateGuild, setInviteInboxOpen } = useGuildDialogs();
  const channels = useChannelStore((state) => state.channels);
  const channelsStatus = useChannelStore((state) => state.channelsStatus);
  const { getParticipants } = useChannelStore();
  const users = useUserStore((state) => state.users);
  const reads = useReadStore((state) => state.reads);
  const rosters = useVoiceStore((state) => state.rosters);
  const { getCurrentUser } = useAuth();
  const navigate = useNavigate();
  const startTour = useTourStore((state) => state.start);
  const user = getCurrentUser();

  const all = Object.values(channels);
  const guildName = (id: string | null | undefined) =>
    guilds.find((g) => g.id === id)?.name ?? "Guild";
  const pathOf = (channel: Channel) =>
    DIRECT_CHANNEL_TYPES.includes(channel.type)
      ? `/dm/${channel.id}`
      : `/guild/${channel.guild_id}/channel/${channel.id}`;
  const dmName = (channel: Channel) => {
    if (channel.type === ChannelType.GROUP_DM && channel.name) return channel.name;
    const names = getParticipants(channel.id)
      .map((id) => users[id]?.username)
      .filter(Boolean);
    return names.join(", ") || "Conversation";
  };

  // Calls running right now, in any channel you can join. The roster is the
  // SFU's, relayed by webhook, so this is who is actually there.
  const liveCalls = all.filter(
    (channel) =>
      (channel.type === ChannelType.GUILD_VOICE ||
        DIRECT_CHANNEL_TYPES.includes(channel.type)) &&
      (rosters[channel.id] ?? []).length > 0
  );

  // Conversations by last activity: DMs, groups and guild text channels alike,
  // since "where did someone last say something" does not care which it is.
  const recent = all
    .filter(
      (channel) =>
        channel.type !== ChannelType.GUILD_VOICE && reads[channel.id]?.lastMessageAt
    )
    .sort(
      (a, b) =>
        Date.parse(reads[b.id]!.lastMessageAt!) -
        Date.parse(reads[a.id]!.lastMessageAt!)
    )
    .slice(0, RECENT_LIMIT);

  const waiting = friendRequests.length + invites.length;
  const unreadTotal = Object.values(reads).filter((r) => r.unread > 0).length;
  const firstRun =
    channelsStatus === "ready" &&
    guildsLoaded &&
    guilds.length === 0 &&
    !all.some((c) => DIRECT_CHANNEL_TYPES.includes(c.type));

  const status = [
    unreadTotal &&
      `${unreadTotal} conversation${unreadTotal === 1 ? "" : "s"} with new messages`,
    liveCalls.length && `${liveCalls.length} call${liveCalls.length === 1 ? "" : "s"} going`,
  ]
    .filter(Boolean)
    .join(" · ");

  return (
    <div className="flex min-w-0 flex-1 flex-col bg-ink-950">
      <ViewHeader title="Home" />

      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl px-5 py-8 sm:px-8 sm:py-12">
          <div className="flex items-center gap-4">
            <Avatar name={user?.username} seed={user?.id} size="lg" />
            <div className="min-w-0 flex-1">
              <h1 className="truncate text-2xl font-bold text-white">
                {greeting()}, {user?.username ?? "there"}
              </h1>
              <p className="mt-0.5 text-sm text-ink-300">
                {status ||
                  (channelsStatus === "error"
                    ? "Couldn't load your conversations."
                    : channelsStatus === "loading"
                    ? "Loading…"
                    : firstRun
                    ? "Nothing here yet."
                    : "All caught up.")}
              </p>
            </div>
          </div>

          {firstRun ? (
            <>
              <SectionTitle>Get started</SectionTitle>
              <div className="grid gap-3 sm:grid-cols-2">
                <Card
                  title="Add a friend"
                  body="Send a request by username. Their DM opens the moment they accept."
                  icon={<FiUserPlus size={20} />}
                  onClick={() => openAddFriend(true)}
                />
                <Card
                  title="Create a guild"
                  body="Get a text and a voice channel, then invite people in."
                  icon={<FiPlus size={20} />}
                  onClick={() => openCreateGuild(true)}
                />
              </div>
            </>
          ) : null}

          {liveCalls.length > 0 && (
            <>
              <SectionTitle>Calls going on</SectionTitle>
              <ul className="space-y-1.5">
                {liveCalls.map((channel) => {
                  const people = rosters[channel.id] ?? [];
                  const isDirect = DIRECT_CHANNEL_TYPES.includes(channel.type);
                  return (
                    <li key={channel.id}>
                      <Link
                        to={pathOf(channel)}
                        className="flex items-center gap-3 rounded-xl border border-emerald-400/25 bg-emerald-400/[0.06] px-3.5 py-3 transition-colors hover:bg-emerald-400/[0.1]"
                      >
                        {isDirect ? (
                          <FiPhone className="shrink-0 text-emerald-300" size={16} />
                        ) : (
                          <FiVolume2 className="shrink-0 text-emerald-300" size={16} />
                        )}
                        <span className="min-w-0 flex-1">
                          <span className="block truncate text-sm font-medium text-white">
                            {isDirect ? dmName(channel) : channel.name}
                          </span>
                          <span className="block truncate text-xs text-ink-300">
                            {isDirect ? "Call" : guildName(channel.guild_id)} ·{" "}
                            {people
                              .map((id) => users[id]?.username ?? "someone")
                              .join(", ")}
                          </span>
                        </span>
                        <span className="flex -space-x-2">
                          {people.slice(0, 3).map((id) => (
                            <Avatar
                              key={id}
                              name={users[id]?.username}
                              seed={id}
                              size="sm"
                              className="ring-2 ring-ink-950"
                            />
                          ))}
                        </span>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </>
          )}

          {waiting > 0 && (
            <>
              <SectionTitle>Waiting on you</SectionTitle>
              <ul className="space-y-1.5">
                {friendRequests.length > 0 && (
                  <li>
                    <Link
                      to="/dm?tab=incoming"
                      className="flex items-center gap-3 rounded-xl px-3.5 py-3 text-sm text-ink-100 transition-colors hover:bg-white/[0.04]"
                    >
                      <FiUsers className="shrink-0 text-rain-300" size={16} />
                      <span className="flex-1">
                        {friendRequests.length === 1
                          ? `${users[friendRequests[0].from_user_id]?.username ?? "Someone"} wants to be friends`
                          : `${friendRequests.length} friend requests`}
                      </span>
                      {/* The sentence already says one; a badge repeats it */}
                      <Badge count={friendRequests.length > 1 ? friendRequests.length : 0} />
                    </Link>
                  </li>
                )}
                {invites.length > 0 && (
                  <li>
                    <button
                      onClick={() => setInviteInboxOpen(true)}
                      className="flex w-full items-center gap-3 rounded-xl px-3.5 py-3 text-left text-sm text-ink-100 transition-colors hover:bg-white/[0.04]"
                    >
                      <FiMail className="shrink-0 text-rain-300" size={16} />
                      <span className="flex-1">
                        {invites.length === 1
                          ? `Invited to ${invites[0].guild_name}`
                          : `${invites.length} guild invitations`}
                      </span>
                      <Badge count={invites.length > 1 ? invites.length : 0} />
                    </button>
                  </li>
                )}
              </ul>
            </>
          )}

          {recent.length > 0 && (
            <>
              <SectionTitle>Recent conversations</SectionTitle>
              <ul className="space-y-0.5">
                {recent.map((channel) => {
                  const read = reads[channel.id]!;
                  const isDirect = DIRECT_CHANNEL_TYPES.includes(channel.type);
                  const isGroup = channel.type === ChannelType.GROUP_DM;
                  const other = getParticipants(channel.id)[0];
                  return (
                    <li key={channel.id}>
                      <Link
                        to={pathOf(channel)}
                        className={`flex items-center gap-3 rounded-xl px-3 py-2.5 transition-colors hover:bg-white/[0.04] ${
                          read.unread ? "text-white" : "text-ink-200"
                        }`}
                      >
                        {isDirect && !isGroup ? (
                          <Avatar name={dmName(channel)} seed={other ?? channel.id} size="sm" />
                        ) : (
                          <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white/[0.07] text-ink-200">
                            {isGroup ? <FiUsers size={14} /> : <FiHash size={14} />}
                          </span>
                        )}
                        <span className="min-w-0 flex-1">
                          <span
                            className={`block truncate text-sm ${
                              read.unread ? "font-semibold" : ""
                            }`}
                          >
                            {isDirect ? dmName(channel) : channel.name}
                          </span>
                          {!isDirect && (
                            <span className="block truncate text-xs text-ink-400">
                              {guildName(channel.guild_id)}
                            </span>
                          )}
                        </span>
                        <Badge count={read.unread} />
                        <time
                          dateTime={read.lastMessageAt!}
                          title={new Date(read.lastMessageAt!).toLocaleString()}
                          className="w-12 shrink-0 whitespace-nowrap text-right text-xs text-ink-400"
                        >
                          {sinceLabel(read.lastMessageAt!)}
                        </time>
                      </Link>
                    </li>
                  );
                })}
              </ul>
            </>
          )}

          {guilds.length > 0 && (
            <>
              <SectionTitle>Your guilds</SectionTitle>
              <div className="flex flex-wrap gap-2">
                {guilds.map((guild) => (
                  <button
                    key={guild.id}
                    onClick={() => navigate(`/guild/${guild.id}`)}
                    className="flex items-center gap-2.5 rounded-xl border border-white/[0.07] py-2 pl-2 pr-3.5 transition-colors hover:border-white/15 hover:bg-white/[0.04]"
                  >
                    <Avatar
                      name={guild.name}
                      seed={guild.id}
                      src={guild.icon_url ?? null}
                      size="sm"
                    />
                    <span className="max-w-[12rem] truncate text-sm text-ink-100">
                      {guild.name}
                    </span>
                  </button>
                ))}
              </div>
            </>
          )}

          <div className="mt-10 flex flex-wrap items-center gap-2 border-t border-white/[0.06] pt-5">
            {!firstRun && (
              <>
              <Button
                size="sm"
                variant="ghost"
                icon={<FiUserPlus size={14} />}
                onClick={() => openAddFriend(true)}
              >
                Add a friend
              </Button>
              <Button
                size="sm"
                variant="ghost"
                icon={<FiPlus size={14} />}
                onClick={() => openCreateGuild(true)}
              >
                Create a guild
              </Button>
              </>
            )}
              {/* Always offered: someone who dismissed the tour has no other
                  way back to it. */}
              <Button
                size="sm"
                variant="ghost"
                icon={<FiCompass size={14} />}
                onClick={startTour}
              >
                Take the tour
              </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
