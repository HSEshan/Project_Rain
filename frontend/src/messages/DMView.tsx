import { useEffect, useRef, useState } from "react";
import { Navigate, useParams } from "react-router-dom";
import { FiAtSign, FiUsers } from "react-icons/fi";
import { useChannel, useChannels, useParticipants } from "../shared/channelQueries";
import { useUserStore } from "../shared/userStore";
import { ChannelType } from "../shared/types";
import CallBar, { CallButton } from "../voice/CallBar";
import { MessageView } from "./MessageView";
import GroupDMPanel from "./GroupDMPanel";
import { useGroupDMStore } from "./groupDMStore";

/**
 * Route element for /dm/:dmId, for both a two-person DM and a group.
 *
 * The two differ in three places and nowhere else: the title, whether there is
 * a member panel, and the icon. Messages, calls and events are identical, which
 * is why a group DM needed no new view.
 */
export function DMView() {
  const { dmId } = useParams<{ dmId: string }>();
  const { getUser: getUserFromStore, fetchUsers } = useUserStore();
  const [membersOpen, setMembersOpen] = useState(false);

  const participants = useParticipants()[dmId ?? ""] ?? [];
  const channel = useChannel(dmId);
  const isGroup = channel?.type === ChannelType.GROUP_DM;
  const { data: channels, isPending } = useChannels();

  // A group's participants may include people no view has loaded yet.
  useEffect(() => {
    if (participants.length > 0) fetchUsers(participants);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [participants.length, fetchUsers]);

  // Closing the panel when moving between channels stops it opening on a
  // two-person DM, which has no roster to manage.
  useEffect(() => {
    setMembersOpen(false);
  }, [dmId]);

  // Left in another tab (or the last member out deleted it): the channel was
  // here and the refetch that `channels_changed` triggers no longer has it.
  // Only a channel this view has shown counts as gone. One it has not seen
  // yet may simply be newer than the list, such as a DM opened from a
  // profile card a moment after a friend request was accepted elsewhere.
  const shown = useRef<string | null>(null);
  if (channel) shown.current = dmId ?? null;
  const gone =
    !!dmId && !channel && !!channels && shown.current === dmId;
  const forgetRoster = useGroupDMStore((state) => state.forget);
  useEffect(() => {
    if (gone && dmId) forgetRoster(dmId);
  }, [gone, dmId, forgetRoster]);

  if (!dmId) return null;
  if (gone) return <Navigate to="/dm" replace />;

  const names = participants
    .map((participantId) => getUserFromStore(participantId)?.username)
    .filter(Boolean)
    .join(", ");

  // A group can be named or unnamed; an unnamed one is titled by who is in it,
  // the way Discord does it.
  // "Loading…" only while something is actually loading: after a failed
  // channel fetch it would never resolve.
  const title =
    (isGroup ? channel?.name || names : names) ||
    (isPending ? "Loading…" : "Conversation");

  return (
    <>
      <MessageView
        channelId={dmId}
        title={title}
        icon={isGroup ? <FiUsers size={16} /> : <FiAtSign size={16} />}
        subtitle={
          isGroup ? `Group of ${participants.length + 1}` : "Direct message"
        }
        actions={
          <>
            {/* Top right, where a call button lives in every other chat app.
                The strip above the composer only appears once a call exists. */}
            <CallButton channelId={dmId} />
            {isGroup && (
              <button
                onClick={() => setMembersOpen((open) => !open)}
                aria-label="Members"
                className="rounded-control p-2 text-fog transition-colors hover:bg-raised hover:text-white"
              >
                <FiUsers size={17} />
              </button>
            )}
          </>
        }
        aboveComposer={<CallBar channelId={dmId} />}
      />

      {isGroup && membersOpen && (
        <GroupDMPanel channelId={dmId} onClose={() => setMembersOpen(false)} />
      )}
    </>
  );
}
