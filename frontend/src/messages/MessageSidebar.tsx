import { useShallow } from "zustand/react/shallow";
import { Link, useMatch } from "react-router-dom";
import { FiPlus, FiUserPlus, FiUsers } from "react-icons/fi";
import { useChannelStore } from "../shared/channelStore";
import { useUserStore } from "../shared/userStore";
import { useUiStore } from "../shared/uiStore";
import { useIncomingRequests } from "../friends/queries";
import { ChannelType } from "../shared/types";
import { useVoiceStore } from "../voice/voiceStore";
import { useReadStore } from "../shared/readStore";
import Avatar from "../shared/Avatar";
import Badge from "../shared/Badge";
import { Button } from "../shared/Button";
import SidePanel from "../shared/SidePanel";

export function MessageSidebar() {
  const {
    getDMChannels,
    getParticipants,
    fetchUserChannels,
    fetchDMChannelParticipants,
  } = useChannelStore();
  // The list and the names in it come from two requests; a retry needs both.
  const retry = async () => {
    await fetchUserChannels();
    await fetchDMChannelParticipants();
  };
  const channelsStatus = useChannelStore((state) => state.channelsStatus);
  const { data: friendRequests = [] } = useIncomingRequests();
  const setAddFriendOpen = useUiStore((state) => state.setAddFriendOpen);
  const { getUser: getUserFromStore } = useUserStore();
  const setGroupCreateOpen = useUiStore((state) => state.setGroupCreateOpen);
  const rosters = useVoiceStore((state) => state.rosters);
  // dmId belongs to a child route, so it is read from the URL directly
  const dmId = useMatch("/dm/:dmId")?.params.dmId;
  const onFriends = !!useMatch("/dm");
  const channels = getDMChannels();
  const reads = useReadStore(
    useShallow((state) =>
      Object.fromEntries(channels.map(({ id }) => [id, state.reads[id]]))
    )
  );
  // Most recent conversation first, as every messenger orders them. A channel
  // with no messages sorts by when it was made.
  const activity = (id: string, createdAt: string) =>
    Date.parse(reads[id]?.lastMessageAt ?? createdAt);
  channels.sort(
    (a, b) => activity(b.id, b.created_at) - activity(a.id, a.created_at)
  );

  const participantNames = (channelId: string) =>
    getParticipants(channelId)
      .map((participant) => getUserFromStore(participant)?.username)
      .filter(Boolean)
      .join(", ");

  return (
    <SidePanel label="Direct messages">
      <div className="flex h-14 shrink-0 items-center px-4">
        <h2 className="text-[15px] font-semibold text-white">Messages</h2>
      </div>

      <div className="px-3 pb-3">
        <Link
          to="/dm"
          className={`flex items-center gap-2.5 rounded-xl px-3 py-2.5 text-sm transition-colors ${
            onFriends
              ? "bg-white/[0.07] text-white"
              : "text-ink-300 hover:bg-white/[0.04] hover:text-white"
          }`}
        >
          <FiUsers size={16} className="shrink-0" />
          <span className="flex-1">Friends</span>
          <Badge count={friendRequests.length} />
        </Link>
      </div>

      <div className="flex items-center justify-between px-4 pb-1.5">
        <span className="text-[10px] font-semibold uppercase tracking-widest text-ink-400">
          Direct messages
        </span>
        <span className="flex items-center gap-0.5">
          <button
            onClick={() => setGroupCreateOpen(true)}
            aria-label="New group"
            title="New group"
            className="flex h-8 w-8 items-center justify-center rounded-md text-ink-400 transition-colors hover:bg-white/5 hover:text-white"
          >
            <FiUsers size={14} />
          </button>
          <button
            onClick={() => setAddFriendOpen(true)}
            aria-label="Add friend"
            title="Add friend"
            className="flex h-8 w-8 items-center justify-center rounded-md text-ink-400 transition-colors hover:bg-white/5 hover:text-white"
          >
            <FiPlus size={14} />
          </button>
        </span>
      </div>

      <div className="flex-1 space-y-0.5 overflow-y-auto px-3 pb-4">
        {channels.length === 0 && channelsStatus === "loading" ? (
          <div role="status" aria-label="Loading conversations" className="space-y-1">
            {[60, 45, 70].map((w) => (
              <div
                key={w}
                className="flex items-center gap-2.5 px-2.5 py-2 motion-safe:animate-pulse"
              >
                <span className="h-8 w-8 shrink-0 rounded-full bg-white/[0.06]" />
                <span
                  className="h-3 rounded bg-white/[0.06]"
                  style={{ width: `${w}%` }}
                />
              </div>
            ))}
          </div>
        ) : channels.length === 0 && channelsStatus === "error" ? (
          <div role="alert" className="space-y-2 px-1 py-3">
            <p className="text-xs leading-relaxed text-ink-300">
              Couldn't load your conversations.
            </p>
            <Button
              size="sm"
              variant="secondary"
              onClick={() => void retry()}
            >
              Try again
            </Button>
          </div>
        ) : channels.length === 0 ? (
          <p className="px-1 py-3 text-xs leading-relaxed text-ink-400">
            No conversations yet. Add a friend and a DM appears here the moment
            they accept.
          </p>
        ) : (
          channels.map((channel) => {
            const isGroup = channel.type === ChannelType.GROUP_DM;
            const members = participantNames(channel.id);
            const name =
              (isGroup ? channel.name || members : members) || "Loading…";
            // Someone is in a call here. The roster is filled by the same
            // VOICE_STATE events the call bar uses, so this needs no extra
            // request: it is the sidebar's version of a ringing phone.
            const inCall = (rosters[channel.id] ?? []).length > 0;
            const unread = dmId === channel.id ? 0 : reads[channel.id]?.unread ?? 0;

            return (
              <Link
                key={channel.id}
                to={`/dm/${channel.id}`}
                className={`flex items-center gap-2.5 rounded-xl px-2.5 py-2 text-sm transition-colors ${
                  dmId === channel.id
                    ? "bg-white/[0.07] text-white"
                    : unread
                    ? "font-semibold text-white hover:bg-white/[0.04]"
                    : "text-ink-300 hover:bg-white/[0.04] hover:text-white"
                }`}
                aria-label={
                  unread
                    ? `${name}, ${unread} unread message${unread === 1 ? "" : "s"}${
                        inCall ? ", call in progress" : ""
                      }`
                    : undefined
                }
              >
                {isGroup ? (
                  <span className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-white/[0.07] text-ink-200">
                    <FiUsers size={14} />
                  </span>
                ) : (
                  // Seeded by the other person, as every avatar is, so the
                  // colour and photo match the chat beside it.
                  <Avatar
                    name={name}
                    seed={getParticipants(channel.id)[0] ?? channel.id}
                    size="sm"
                  />
                )}
                <span className="min-w-0 flex-1 truncate">{name}</span>
                <Badge count={unread} />
                {inCall && (
                  <span
                    title="Call in progress"
                    aria-label="Call in progress"
                    className="h-2 w-2 shrink-0 rounded-full bg-emerald-400"
                  />
                )}
              </Link>
            );
          })
        )}
      </div>

      <div className="px-3 pb-4">
        <button
          onClick={() => setGroupCreateOpen(true)}
          className="flex w-full items-center gap-2 rounded-xl border border-dashed border-white/[0.09] px-3 py-2 text-xs text-ink-400 transition-colors hover:border-white/20 hover:text-white"
        >
          <FiUserPlus size={14} />
          New group
        </button>
      </div>
    </SidePanel>
  );
}
