import { useEffect } from "react";
import {
  FiMic,
  FiMicOff,
  FiMonitor,
  FiPhone,
  FiPhoneOff,
  FiVideo,
  FiVideoOff,
  FiVolume2,
  FiVolumeX,
} from "react-icons/fi";
import { useAuth } from "../auth/AuthContext";
import Avatar from "../shared/Avatar";
import { Button } from "../shared/Button";
import { useUserStore } from "../shared/userStore";
import { ScreenTile, VideoTile } from "./VideoView";
import VolumeControl from "./VolumeControl";
import { callParticipants, canShareScreen, useVoiceStore } from "./voiceStore";

/**
 * Calling inside a DM or a group DM, in two pieces.
 *
 * `CallButton` is the way in and lives in the view header, top right, where
 * every other chat app puts it. `CallBar` is the strip above the composer and
 * appears **only while a call exists**: who is in it, and the controls if you
 * are one of them.
 *
 * Splitting them keeps one action in one place. The strip deliberately does not
 * repeat the join button, because the header already owns starting and joining.
 *
 * A guild voice channel is a room you walk into and stand in, so it gets a
 * whole view. A DM call is an event: it starts, the other side has to find out,
 * and it ends. It needs no new plumbing for that — the roster comes from the
 * same webhook-driven VOICE_STATE events that fill a guild channel's roster,
 * and those reach every member of the channel whether or not they are in the
 * room, which is what lets the other side ring.
 */

/**
 * Shared state for both pieces.
 *
 * `fetchOnMount` belongs to the header button alone, because that is the one
 * that is always rendered. A call may have started before this view was opened
 * and nothing else would ask; letting both components fetch would just be the
 * same request twice.
 */
function useCallState(channelId: string, fetchOnMount = false) {
  const voice = useVoiceStore();
  const { getRoster, fetchRoster, activeChannelId, remoteNames } = voice;
  const { getCurrentUser } = useAuth();
  const { getUser, fetchUsers } = useUserStore();

  const serverRoster = getRoster(channelId);
  const roster = callParticipants(channelId, voice);
  const selfId = getCurrentUser()?.id;

  useEffect(() => {
    if (fetchOnMount) void fetchRoster(channelId);
  }, [channelId, fetchOnMount, fetchRoster]);

  useEffect(() => {
    if (serverRoster.length > 0) void fetchUsers(serverRoster);
  }, [serverRoster, fetchUsers]);

  const others = roster.filter((id) => id !== selfId);

  return {
    roster,
    others,
    inThisCall: activeChannelId === channelId,
    names: others
      .map((id) => getUser(id)?.username ?? (activeChannelId === channelId ? remoteNames[id] : undefined))
      .filter(Boolean)
      .join(", "),
    getUser,
  };
}

/** Header action: start a call, or join the one already running. */
export function CallButton({ channelId }: { channelId: string }) {
  const { roster, inThisCall } = useCallState(channelId, true);
  const { join, connecting } = useVoiceStore();

  // While you are in the call the strip below carries the controls, including
  // hanging up, so a second control here would be one too many.
  if (inThisCall) return null;

  if (roster.length > 0) {
    return (
      <Button
        size="sm"
        variant="primary"
        icon={<FiPhone size={14} />}
        loading={connecting}
        onClick={() => void join(channelId)}
      >
        Join call
      </Button>
    );
  }

  return (
    <button
      onClick={() => void join(channelId)}
      disabled={connecting}
      aria-label="Start a call"
      title="Start a call"
      className="rounded-control p-2 text-fog transition-colors hover:bg-raised hover:text-white disabled:opacity-50"
    >
      <FiPhone size={17} />
    </button>
  );
}

/** The strip above the composer. Nothing at all when there is no call. */
export default function CallBar({ channelId }: { channelId: string }) {
  const { roster, others, inThisCall, names, getUser } = useCallState(channelId);
  const {
    leave,
    toggleMute,
    toggleDeafen,
    toggleCamera,
    toggleScreenShare,
    muted,
    deafened,
    cameraOn,
    sharing,
    videos,
    screens,
    error,
    speaking,
  } = useVoiceStore();
  const { getCurrentUser } = useAuth();
  const selfId = getCurrentUser()?.id;

  if (!inThisCall && roster.length === 0) return null;

  const circle =
    "flex h-9 w-9 items-center justify-center rounded-full transition-colors";

  // Cameras that are on, in roster order. Only ever populated while we are in
  // the call: video comes from the room, and outside it there is none to show.
  const onCamera = roster.filter((userId) => videos[userId]);
  const sharers = roster.filter((userId) => screens[userId]);
  const tiles = onCamera.length + sharers.length;
  // One screen is what everyone is looking at, so it gets a row of its own;
  // two or more sit side by side like cameras do
  const soloScreen = sharers.length === 1;

  return (
    <div className="shrink-0 px-3 pt-2 sm:px-6">
      {/* A DM call has no view of its own, so video gets a stage above the
          strip, capped in height so the conversation stays readable under it. */}
      {inThisCall && tiles > 0 && (
        <div
          className={`mb-2 grid max-h-[45dvh] gap-2 overflow-y-auto ${
            tiles === 1 ? "grid-cols-1 justify-items-center" : "grid-cols-2"
          }`}
        >
          {sharers.map((userId) => (
            <ScreenTile
              key={`screen-${userId}`}
              userId={userId}
              track={screens[userId]}
              isSelf={userId === selfId}
              // As wide as fits the stage's height, so the whole screen shows
              // without scrolling inside the stage
              className={
                soloScreen
                  ? "col-span-full w-[min(100%,48rem,calc(45dvh*16/9))] justify-self-center"
                  : "w-full"
              }
            />
          ))}
          {onCamera.map((userId) => (
            <VideoTile
              key={userId}
              userId={userId}
              track={videos[userId]}
              isSelf={userId === selfId}
              muted={userId === selfId && muted}
              className={tiles === 1 ? "w-full max-w-xl" : "w-full"}
            />
          ))}
        </div>
      )}
      <div
        className={`flex flex-wrap items-center gap-3 rounded-card border px-3 py-2.5 ${
          inThisCall
            ? "border-live/25 bg-live/[0.06]"
            : "border-line-strong bg-surface"
        }`}
      >
        <span className="flex -space-x-2">
          {roster.slice(0, 4).map((userId) => (
            <Avatar
              key={userId}
              name={getUser(userId)?.username}
              seed={userId}
              size="xs"
              speaking={speaking[userId] ?? false}
              className="ring-2 ring-canvas"
            />
          ))}
        </span>

        <span className="min-w-0 flex-1 basis-40 break-words text-sm">
          {inThisCall ? (
            <span className="text-live">
              In a call{names ? ` with ${names}` : ", waiting for someone"}
            </span>
          ) : (
            <span className="text-white">
              {names || "Someone"} {others.length > 1 ? "are" : "is"} in a call
            </span>
          )}
        </span>

        {inThisCall && (
          <span className="ml-auto flex items-center gap-1.5">
            <button
              onClick={() => void toggleMute()}
              title={muted ? "Unmute" : "Mute"}
              aria-label={muted ? "Unmute" : "Mute"}
              className={`${circle} ${
                muted
                  ? "bg-danger/20 text-danger hover:bg-danger/30"
                  : "bg-line text-mist hover:bg-line-strong"
              }`}
            >
              {muted ? <FiMicOff size={15} /> : <FiMic size={15} />}
            </button>
            <button
              onClick={() => void toggleDeafen()}
              title={deafened ? "Undeafen" : "Deafen"}
              aria-label={deafened ? "Undeafen" : "Deafen"}
              className={`${circle} ${
                deafened
                  ? "bg-danger/20 text-danger hover:bg-danger/30"
                  : "bg-line text-mist hover:bg-line-strong"
              }`}
            >
              {deafened ? <FiVolumeX size={15} /> : <FiVolume2 size={15} />}
            </button>
            <button
              onClick={() => void toggleCamera()}
              title={cameraOn ? "Turn camera off" : "Turn camera on"}
              aria-label={cameraOn ? "Turn camera off" : "Turn camera on"}
              className={`${circle} ${
                cameraOn
                  ? "bg-white text-canvas hover:bg-mist"
                  : "bg-line text-mist hover:bg-line-strong"
              }`}
            >
              {cameraOn ? <FiVideo size={15} /> : <FiVideoOff size={15} />}
            </button>
            {canShareScreen && (
              <button
                onClick={() => void toggleScreenShare()}
                title={sharing ? "Stop sharing your screen" : "Share your screen"}
                aria-label={sharing ? "Stop sharing your screen" : "Share your screen"}
                className={`${circle} ${
                  sharing
                    ? "bg-white text-canvas hover:bg-mist"
                    : "bg-line text-mist hover:bg-line-strong"
                }`}
              >
                <FiMonitor size={15} />
              </button>
            )}
            <VolumeControl compact />
            <button
              onClick={() => void leave()}
              title="Hang up"
              aria-label="Hang up"
              className={`${circle} bg-danger text-canvas hover:bg-danger/85`}
            >
              <FiPhoneOff size={15} />
            </button>
          </span>
        )}
      </div>

      {inThisCall && error && (
        <p className="mt-1.5 px-1 text-[11px] text-danger">{error}</p>
      )}
    </div>
  );
}
