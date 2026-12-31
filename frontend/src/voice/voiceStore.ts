import type {
  LocalAudioTrack,
  Participant,
  RemoteParticipant,
  RemoteTrack,
  RemoteTrackPublication,
  Room,
  TrackPublication,
  VideoTrack,
} from "livekit-client";
import { create } from "zustand";
import { eventBus } from "../realtime/EventBus";
import { onResync } from "../shared/resync";
import { onSnapshot } from "../shared/snapshot";
import { onChannels } from "../shared/channelQueries";
import { EventAction, EventType, type EventPayload } from "../realtime/eventType";
import { getVoiceParticipants, joinVoiceChannel, livekitUrl } from "./apiClient";
import { filterIncoming } from "./noise/incomingNoise";
import { setNoiseFilter, type NoiseModel, type StopReason } from "./noise/noiseFilter";

/**
 * One voice session at a time, plus the roster of every voice channel we know
 * about.
 *
 * `rosters` mirrors what LiveKit reports, relayed by the server as VOICE_STATE
 * events, and drives the participant list under each channel in the sidebar —
 * which people who have not joined still need to see. This client never tells
 * the server who is in a room: it used to, and a refresh or a crash then left
 * the user listed forever. Connecting and disconnecting the `Room` is the only
 * thing that changes presence now.
 */

type VoiceStore = {
  rosters: Record<string, string[]>;
  activeChannelId: string | null;
  connecting: boolean;
  error: string | null;
  muted: boolean;
  deafened: boolean;
  /**
   * Whether you were muted before you deafened yourself, so undeafening can
   * put you back. Null means there is nothing to restore — either you are not
   * deafened, or you changed your mute by hand while deafened and that later
   * choice is the one to keep.
   */
  mutedBeforeDeafen: boolean | null;
  /**
   * Who is talking right now, as a map so a component can subscribe to one
   * person and re-render only when *that* boolean flips. An array here would
   * give every roster on screen a new identity on every speaker change.
   *
   * Only ever populated for the room we are connected to: LiveKit computes
   * this from audio levels, and we do not receive them for a room we are not
   * in. Nobody can see who is talking in a channel they have not joined, which
   * is also how Discord behaves.
   */
  speaking: Record<string, boolean>;
  /**
   * Remote users we currently hold audio for, which is exactly the set a volume
   * slider can do anything about. Not the roster: someone can be in the room
   * with no microphone published.
   */
  audible: string[];
  /** Master output, 0 to 1. Applies to everyone we can hear. */
  outputVolume: number;
  /** Per-person trim, 0 to 1, remembered across sessions. */
  userVolumes: Record<string, number>;
  /** Whether we are publishing our camera. */
  cameraOn: boolean;
  /**
   * Camera video by user id, for everyone in the room whose camera is on right
   * now, ourselves included. A tile renders video when its user has an entry
   * and an avatar when they do not, so this is the whole contract between the
   * room and the UI. Only ever the room we are in, like `speaking`.
   */
  videos: Record<string, VideoTrack>;
  /** Whether we are sharing our screen (or a window or tab). */
  sharing: boolean;
  /**
   * Shared screens by user id, ours included, the same contract as `videos`.
   * Kept apart from cameras because someone can share and show their face at
   * once, and the two are drawn differently: a screen is read, not glanced at.
   */
  screens: Record<string, VideoTrack>;
  /** LiveKit can see participants before the server roster catches up. */
  remoteNames: Record<string, string>;
  /** Noise cancellation for your own microphone, as you want it. */
  noiseFilter: "off" | NoiseModel;
  /** It is being changed, which the first time is a download. */
  noiseFilterBusy: boolean;
  /** Whose microphones are filtered on their way in. Only what you hear. */
  reducedNoise: Record<string, boolean>;
  /** Not in React state: mutating a Room does not re-render anything. */
  room: Room | null;

  getRoster: (channelId: string) => string[];
  fetchRoster: (channelId: string) => Promise<void>;
  join: (channelId: string) => Promise<void>;
  leave: () => Promise<void>;
  toggleMute: () => Promise<void>;
  toggleDeafen: () => Promise<void>;
  toggleCamera: () => Promise<void>;
  toggleScreenShare: () => Promise<void>;
  chooseNoiseFilter: (noiseFilter: "off" | NoiseModel) => Promise<void>;
  setReducedNoise: (userId: string, on: boolean) => Promise<void>;
  setOutputVolume: (volume: number) => void;
  setUserVolume: (userId: string, volume: number) => void;
  reset: () => void;
};

/**
 * `livekit-client` is loaded on first join, not at startup.
 *
 * It is most of the bundle (the main chunk was 951 kB with it, 272 kB gzip),
 * and every guild route pulled it in through this store, so everyone paid for
 * it on page load whether or not they ever joined a call. Only types are
 * imported statically; `import type` is erased, so nothing here reaches the
 * main chunk. The promise is cached, and a failed load clears it so the next
 * join can try again rather than inheriting the rejection forever.
 */
type LiveKit = typeof import("livekit-client");
let livekitModule: LiveKit | null = null;
let livekitLoading: Promise<LiveKit> | null = null;

/**
 * The join in progress. Its room is not in the store until the microphone is
 * settled, so without this nothing else could reach it: signing out while it
 * connected left it to finish, switch the microphone on and show a call in a
 * signed-out app.
 */
interface JoinAttempt {
  room: Room | null;
  /** The room went away before joining finished. */
  lost: boolean;
}
let joinAttempt: JoinAttempt | null = null;

function loadLivekit(): Promise<LiveKit> {
  if (!livekitLoading) {
    livekitLoading = import("livekit-client").then(
      (module) => {
        livekitModule = module;
        return module;
      },
      (error: unknown) => {
        livekitLoading = null;
        throw error;
      }
    );
  }
  return livekitLoading;
}

/**
 * Remote audio elements, kept out of React so nothing can unmount them.
 *
 * Keyed by track sid because that is what an unsubscribe gives us, and carrying
 * the user id because that is what a volume setting is attached to. One
 * participant can publish more than one audio track, so this is many-to-one.
 */
interface RemoteAudio {
  element: HTMLAudioElement;
  userId: string;
  /** Not the sound of a shared screen, which may well be music. */
  isMicrophone: boolean;
  /** Set while its noise is filtered. */
  stopFilter?: () => void;
}
const audioElements = new Map<string, RemoteAudio>();

/**
 * Volume preferences live in `localStorage`, not on the server.
 *
 * "This person is too loud" is a fact about your speakers and your room, not
 * about your account, and it should not follow you to a machine where it is not
 * true. Every access is wrapped: private mode and disabled storage both throw,
 * and losing a volume preference must never be the thing that breaks joining a
 * call.
 */
const OUTPUT_VOLUME_KEY = "rain.voice.outputVolume";
const USER_VOLUMES_KEY = "rain.voice.userVolumes";
const NOISE_FILTER_KEY = "rain.voice.noiseFilter";
const REDUCED_NOISE_KEY = "rain.voice.reducedNoise";

const clampVolume = (volume: number) => Math.min(1, Math.max(0, volume));

function readStoredOutputVolume(): number {
  try {
    const stored = localStorage.getItem(OUTPUT_VOLUME_KEY);
    if (stored === null) return 1;
    const parsed = Number.parseFloat(stored);
    return Number.isFinite(parsed) ? clampVolume(parsed) : 1;
  } catch {
    return 1;
  }
}

function readStoredUserVolumes(): Record<string, number> {
  try {
    const stored = localStorage.getItem(USER_VOLUMES_KEY);
    if (!stored) return {};
    const parsed: unknown = JSON.parse(stored);
    if (!parsed || typeof parsed !== "object") return {};
    // Rebuilt rather than trusted: this is the one input to the store that a
    // person can hand-edit, and a string where a number belongs would end up
    // in `element.volume`, which throws on a value outside 0 to 1.
    return Object.fromEntries(
      Object.entries(parsed as Record<string, unknown>)
        .filter(([, value]) => typeof value === "number" && Number.isFinite(value))
        .map(([userId, value]) => [userId, clampVolume(value as number)])
    );
  } catch {
    return {};
  }
}

function readStoredReducedNoise(): Record<string, boolean> {
  try {
    const users: unknown = JSON.parse(localStorage.getItem(REDUCED_NOISE_KEY) ?? "[]");
    return Array.isArray(users) ? Object.fromEntries(users.map((id) => [String(id), true])) : {};
  } catch {
    return {};
  }
}

function readStoredNoiseFilter(): "off" | NoiseModel {
  try {
    const stored = localStorage.getItem(NOISE_FILTER_KEY);
    // "on" is from when there was one model
    return stored === "on" || stored === "standard" ? "standard" : stored === "light" ? "light" : "off";
  } catch {
    return "off";
  }
}

function persist(key: string, value: string) {
  try {
    localStorage.setItem(key, value);
  } catch {
    // Storage full, private mode, or disabled. The setting still applies to
    // this session; it just will not be here next time.
  }
}

// Track the actual output while the microphone operation is still pending.
let outputMuted = false;

function applyDeafen(deafened: boolean) {
  outputMuted = deafened;
  audioElements.forEach(({ element }) => {
    element.muted = deafened;
  });
}

/**
 * Push the current volumes onto every attached element.
 *
 * Multiplied rather than chosen between: the master is "everything is too
 * loud", the per-person trim is "this one is", and someone who has set both
 * means both. Deafen is deliberately not part of it — that is `element.muted`,
 * so undeafening restores the volume you had rather than resetting it to full.
 */
function applyVolumes() {
  const { outputVolume, userVolumes } = useVoiceStore.getState();
  audioElements.forEach(({ element, userId }) => {
    element.volume = clampVolume(outputVolume * (userVolumes[userId] ?? 1));
  });
}

/** The remote users we hold audio for, for the volume panel to list. */
function audibleUserIds(): string[] {
  return [...new Set([...audioElements.values()].map((entry) => entry.userId))];
}

function setTrack(
  kind: "videos" | "screens",
  userId: string,
  track: VideoTrack | null
) {
  useVoiceStore.setState((state) => {
    const current = state[kind];
    if (track ? current[userId] === track : !current[userId]) return state;
    const next = { ...current };
    if (track) next[userId] = track;
    else delete next[userId];
    return { [kind]: next };
  });
}

const setVideo = (userId: string, track: VideoTrack | null) =>
  setTrack("videos", userId, track);
const setScreen = (userId: string, track: VideoTrack | null) =>
  setTrack("screens", userId, track);

/** The camera, as opposed to a microphone or a screen share. */
function isCamera(publication: TrackPublication): boolean {
  return publication.source === livekitModule?.Track.Source.Camera;
}

/** The picture of a shared screen. Its sound, if any, is an audio track. */
function isScreen(publication: TrackPublication): boolean {
  return publication.source === livekitModule?.Track.Source.ScreenShare;
}

/** Where `getDisplayMedia` does not exist (phones), there is nothing to offer. */
export const canShareScreen =
  typeof navigator !== "undefined" &&
  typeof navigator.mediaDevices?.getDisplayMedia === "function";

/** Rooms with a screen-share start or stop still in flight. See `toggleScreenShare`. */
const screenShareRequests = new WeakSet<Room>();

function attachTrack(
  track: RemoteTrack,
  publication: RemoteTrackPublication,
  participant: RemoteParticipant
) {
  // Only reachable from a Room, which only exists once the module has loaded
  if (!livekitModule) return;
  // Video is not attached here: a tile attaches it to its own <video> element,
  // which is what lets adaptive streaming see how big it is drawn and ask the
  // SFU for a matching layer. A muted camera arrives subscribed but dark.
  if (track.kind === livekitModule.Track.Kind.Video) {
    if (isCamera(publication) && !publication.isMuted) {
      setVideo(participant.identity, track as VideoTrack);
    } else if (isScreen(publication)) {
      setScreen(participant.identity, track as VideoTrack);
    }
    return;
  }
  if (track.kind !== livekitModule.Track.Kind.Audio) return;
  const element = track.attach() as HTMLAudioElement;
  element.autoplay = true;
  element.muted = outputMuted;
  element.style.display = "none";
  document.body.appendChild(element);
  // `identity` is the user id: the join token sets it that way, so every
  // volume preference is keyed by the same id the roster and the profile card
  // use. See the token claims in `rest_api/src/voice/tokens.py`.
  audioElements.set(publication.trackSid, {
    element,
    userId: participant.identity,
    isMicrophone: publication.source === livekitModule.Track.Source.Microphone,
  });
  applyVolumes();
  useVoiceStore.setState({ audible: audibleUserIds() });
  void syncReducedNoise();
}

function detachTrack(
  track: RemoteTrack,
  publication: RemoteTrackPublication,
  participant: RemoteParticipant
) {
  if (track.kind === livekitModule?.Track.Kind.Video) {
    if (isCamera(publication)) setVideo(participant.identity, null);
    else if (isScreen(publication)) setScreen(participant.identity, null);
    return;
  }
  track.detach().forEach((element) => element.remove());
  // LiveKit has often detached it already, and then returns nothing above.
  const audio = audioElements.get(publication.trackSid);
  audio?.stopFilter?.();
  audio?.element.remove();
  audioElements.delete(publication.trackSid);
  useVoiceStore.setState({ audible: audibleUserIds() });
}

let noiseFilterWork: Promise<void> = Promise.resolve();

/**
 * Make the microphone match `noiseFilter`. One change at a time, each reading
 * the wish when its turn comes, so quick clicks end where the last one pointed.
 */
function syncNoiseFilter(room: Room): Promise<void> {
  const left = () => room.state === "disconnected";
  noiseFilterWork = noiseFilterWork.then(async () => {
    if (!livekitModule || left()) return;
    const track = room.localParticipant.getTrackPublication(
      livekitModule.Track.Source.Microphone
    )?.track as LocalAudioTrack | undefined;
    // Swapping a muted microphone would open it for a moment. Unmuting comes
    // back here
    if (!track || track.isMuted) return;
    const wanted = useVoiceStore.getState().noiseFilter;
    const giveUp = (reason: StopReason) => {
      // Not if something else was chosen meanwhile
      if (left() || useVoiceStore.getState().noiseFilter !== wanted) return;
      const next = reason === "slow" && wanted === "standard" ? "light" : "off";
      // Slow is a fact about this device. A failure may be gone next time
      if (reason === "slow") persist(NOISE_FILTER_KEY, next);
      useVoiceStore.setState({
        noiseFilter: next,
        error:
          reason === "failed"
            ? "Noise cancellation is not available right now."
            : next === "light"
              ? "Noise cancellation was switched to Light: this device could not keep up."
              : "Noise cancellation was turned off: this device could not keep up.",
      });
      void syncNoiseFilter(room);
    };
    useVoiceStore.setState({ noiseFilterBusy: true });
    try {
      await setNoiseFilter(track, wanted === "off" ? null : wanted, left, giveUp);
    } catch (error) {
      console.warn("Could not change noise cancellation", error);
      if (wanted !== "off") giveUp("failed");
    } finally {
      useVoiceStore.setState({ noiseFilterBusy: false });
    }
  });
  return noiseFilterWork;
}

let reducedNoiseWork: Promise<void> = Promise.resolve();

/** Make everybody's sound match `reducedNoise`, in turn, like the microphone. */
function syncReducedNoise(): Promise<void> {
  reducedNoiseWork = reducedNoiseWork.then(async () => {
    for (const [sid, audio] of [...audioElements]) {
      const { userId } = audio;
      const wanted = audio.isMicrophone && !!useVoiceStore.getState().reducedNoise[userId];
      if (wanted === !!audio.stopFilter) continue;
      if (!wanted) {
        audio.stopFilter?.();
        audio.stopFilter = undefined;
        continue;
      }
      const giveUp = (reason: StopReason) => {
        audio.stopFilter?.();
        audio.stopFilter = undefined;
        if (audioElements.get(sid) !== audio) return;
        // Not kept for next time: with fewer people it may well work
        useVoiceStore.setState(({ reducedNoise, remoteNames }) => ({
          reducedNoise: { ...reducedNoise, [userId]: false },
          error:
            reason === "slow"
              ? `Reduce noise was turned off for ${remoteNames[userId] ?? "someone"}: this device could not keep up.`
              : "Reduce noise is not available right now.",
        }));
      };
      try {
        const stopFilter = await filterIncoming(audio.element, giveUp);
        // They left, or hung up, while it was getting ready
        if (audioElements.get(sid) === audio) audio.stopFilter = stopFilter;
        else stopFilter();
      } catch (error) {
        console.warn("Could not reduce noise", error);
        giveUp("failed");
      }
    }
  });
  return reducedNoiseWork;
}

function detachAll() {
  outputMuted = false;
  audioElements.forEach(({ element, stopFilter }) => {
    stopFilter?.();
    element.remove();
  });
  audioElements.clear();
}

/**
 * When each channel's roster last changed from an authoritative source.
 *
 * A `fetchRoster` response is a snapshot of the moment it was *issued*, and a
 * VOICE_STATE event that lands while it is in flight describes a later moment.
 * Applying the response anyway rolls the roster back — and the roll-back that
 * matters is the one that removes *you* right after you joined, which is what
 * leaves the view stuck on "waiting for the roster to catch up".
 *
 * Module scope rather than store state: nothing renders from it.
 */
let rosterSequence = 0;
const rosterVersions = new Map<string, number>();

let rosterReplacedAt = 0;

function invalidateRosterRequests() {
  rosterReplacedAt = ++rosterSequence;
  rosterVersions.clear();
}

function markRosterTouched(channelId: string) {
  rosterVersions.set(channelId, ++rosterSequence);
}

// Order requests by issue, even when two start in the same millisecond.
// An older fetch completing first must not suppress a newer join response.
function applyRoster(channelId: string, participants: string[], issued: number) {
  if ((rosterVersions.get(channelId) ?? rosterReplacedAt) > issued) return;
  rosterVersions.set(channelId, issued);
  useVoiceStore.setState((state) => ({
    rosters: { ...state.rosters, [channelId]: participants },
  }));
}

/**
 * Ask the server again until it agrees that we are in the room we joined.
 *
 * The roster is delivered by an event (LiveKit webhook -> rest_api -> Redis ->
 * gateway -> here), and every hop is one where a single message can be lost:
 * an event published to a shard nobody is reading, a gateway that has not
 * registered this channel yet, a Redis blip. Losing it is not fatal to
 * anything except the display, but the display then says "waiting" forever,
 * because nothing was ever going to ask a second time.
 *
 * Bounded and self-cancelling: it stops the moment the server agrees, and the
 * moment we are no longer in that channel. Three tries over about ten seconds
 * is enough for a delivery hiccup and short enough not to paper over a real
 * outage.
 */
const RECONCILE_DELAYS_MS = [1500, 3000, 6000];

async function reconcileRoster(channelId: string, selfId: string | null) {
  for (const delay of RECONCILE_DELAYS_MS) {
    await new Promise((resolve) => setTimeout(resolve, delay));

    const state = useVoiceStore.getState();
    // Left, or switched channels, while we were waiting.
    if (state.activeChannelId !== channelId) return;
    // The event arrived on its own, which is the ordinary case.
    if (selfId && (state.rosters[channelId] ?? []).includes(selfId)) return;

    await state.fetchRoster(channelId);
  }
}

export const useVoiceStore = create<VoiceStore>((set, get) => ({
  rosters: {},
  activeChannelId: null,
  connecting: false,
  error: null,
  muted: false,
  deafened: false,
  mutedBeforeDeafen: null,
  speaking: {},
  audible: [],
  cameraOn: false,
  videos: {},
  sharing: false,
  screens: {},
  outputVolume: readStoredOutputVolume(),
  userVolumes: readStoredUserVolumes(),
  noiseFilter: readStoredNoiseFilter(),
  noiseFilterBusy: false,
  reducedNoise: readStoredReducedNoise(),
  room: null,
  remoteNames: {},

  getRoster: (channelId) => get().rosters[channelId] ?? [],

  fetchRoster: async (channelId) => {
    const issued = ++rosterSequence;
    try {
      const participants = await getVoiceParticipants(channelId);
      applyRoster(channelId, participants, issued);
    } catch (error) {
      console.error("Failed to fetch voice participants", error);
    }
  },

  join: async (channelId) => {
    if (get().activeChannelId === channelId || get().connecting) return;
    // Discord-style: joining a second channel leaves the first
    const leaving = get().activeChannelId ? get().leave() : null;

    set({ connecting: true, error: null });
    const attempt: JoinAttempt = { room: null, lost: false };
    joinAttempt = attempt;
    // `reset` ran, and perhaps another join since: this one owns nothing in the
    // store any more and must not write to it. Asked after every await.
    const abandoned = () => joinAttempt !== attempt;
    // Cameras already on show before the join settles, so their changes count too.
    const ours = () =>
      !abandoned() || (attempt.room !== null && get().room === attempt.room);
    try {
      // Own the switch before waiting, so leave or reset can cancel it.
      if (leaving) {
        await leaving;
        if (abandoned()) return;
      }
      const issued = ++rosterSequence;
      // Fetched alongside the token rather than after it, so the first join
      // costs one round trip of latency rather than two.
      const [session, { Room, RoomEvent }] = await Promise.all([
        joinVoiceChannel(channelId),
        loadLivekit(),
      ]);
      if (abandoned()) return;

      // Apply the snapshot *before* connecting, not after. Our own arrival
      // comes back as a VOICE_STATE event while `connect` is still running,
      // and setting this snapshot afterwards would overwrite it — leaving the
      // panel insisting nobody is in a room we are demonstrably in.
      // READY or a presence event can also arrive during the token request.
      applyRoster(channelId, session.participants, issued);

      // Both only affect video. Adaptive streaming subscribes each video at the
      // size its tile is drawn and pauses one nobody is looking at (a call
      // carried on in CallDock from another page); dynacast stops a publisher
      // sending a simulcast layer no subscriber wants. On one small VPS, SFU
      // bandwidth is the cost of video, and these are what keep it down.
      const room = new Room({ adaptiveStream: true, dynacast: true });
      attempt.room = room;
      // Cleared before connecting, not after: remote cameras are subscribed
      // while `connect` runs, and clearing afterwards would drop them.
      set({ videos: {}, cameraOn: false, screens: {}, sharing: false });

      const refreshParticipants = () => {
        if (get().room !== room) return;
        const remoteNames: Record<string, string> = {};
        room.remoteParticipants?.forEach(({ identity, name }) => {
          remoteNames[identity] = name || identity;
        });
        set({ remoteNames });
      };
      room
        .on(RoomEvent.ParticipantConnected, refreshParticipants)
        .on(RoomEvent.ParticipantDisconnected, refreshParticipants)
        .on(RoomEvent.ParticipantNameChanged, refreshParticipants)
        .on(RoomEvent.Reconnected, refreshParticipants)
        .on(RoomEvent.TrackSubscribed, attachTrack)
        .on(RoomEvent.TrackUnsubscribed, detachTrack)
        .on(RoomEvent.ActiveSpeakersChanged, (speakers: Participant[]) => {
          // Same guard as Disconnected: a late event from the room we just
          // left would otherwise paint speaking rings on the new one.
          if (get().room !== room) return;

          const next: Record<string, boolean> = {};
          speakers.forEach((speaker) => {
            if (speaker.identity) next[speaker.identity] = true;
          });

          // LiveKit already throttles this server-side, but it still fires with
          // an unchanged set — a silence of five seconds is five identical
          // empty arrays. Replacing state each time would re-render every
          // roster, tile and call bar on screen for no visible change, so the
          // comparison is the rate limit that matters.
          const current = get().speaking;
          const currentIds = Object.keys(current);
          const nextIds = Object.keys(next);
          if (
            currentIds.length === nextIds.length &&
            nextIds.every((id) => current[id])
          ) {
            return;
          }
          set({ speaking: next });
        })
        // A camera turned off is muted, not unpublished, so these, not
        // subscribe/unsubscribe, are what a remote camera going dark looks like.
        // They fire for our own camera too.
        .on(RoomEvent.TrackMuted, (publication, participant) => {
          if (!ours() || !isCamera(publication)) return;
          setVideo(participant.identity, null);
        })
        .on(RoomEvent.TrackUnmuted, (publication, participant) => {
          if (
            participant === room.localParticipant &&
            publication.source === livekitModule?.Track.Source.Microphone
          ) {
            void syncNoiseFilter(room);
          }
          if (!ours() || !isCamera(publication) || !publication.track) {
            return;
          }
          setVideo(participant.identity, publication.track as VideoTrack);
        })
        // Every new microphone, also one that was only allowed after joining
        .on(RoomEvent.LocalTrackPublished, (publication) => {
          if (!ours() || publication.source !== livekitModule?.Track.Source.Microphone) return;
          if (get().noiseFilter !== "off") void syncNoiseFilter(room);
        })
        // Sharing ends without us when the browser's own "Stop sharing" is
        // used, or the shared window closes: LiveKit unpublishes the track, and
        // this is the only place we hear about it.
        .on(RoomEvent.LocalTrackUnpublished, (publication, participant) => {
          if (get().room !== room || !isScreen(publication)) return;
          setScreen(participant.identity, null);
          set({ sharing: false });
        })
        .on(RoomEvent.Disconnected, () => {
          // Server-side kick, network loss, or our own leave() — either way the
          // session is over and the UI must stop claiming we are connected.
          //
          // Only if it is still *this* room, though. Switching channels tears
          // down the old room while the new one is connecting, and a late
          // event from the old one would otherwise wipe the new session's
          // state and leave the user connected but shown as disconnected.
          //
          // A room lost while still joining is not in the store yet, so it is
          // noted for `join` to find.
          attempt.lost = true;
          if (get().room !== room) return;
          detachAll();
          set({
            activeChannelId: null,
            room: null,
            remoteNames: {},
            connecting: joinAttempt !== null,
            error: null,
            muted: false,
            deafened: false,
            mutedBeforeDeafen: null,
            speaking: {},
            audible: [],
            cameraOn: false,
            videos: {},
            sharing: false,
            screens: {},
          });
        });

      await room.connect(livekitUrl(session.url_path), session.token);
      if (abandoned()) {
        await room.disconnect();
        return;
      }

      // Connected now, so only a drop from here on counts
      attempt.lost = false;

      // Publishing is a separate failure from connecting. No microphone, or a
      // denied permission prompt, should still leave you able to listen —
      // dropping the whole session for it would be worse than joining muted.
      let micError: string | null = null;
      try {
        await room.localParticipant.setMicrophoneEnabled(true);
      } catch (error) {
        console.warn("Could not enable the microphone", error);
        micError = "No microphone available — you joined muted.";
      }
      if (abandoned()) {
        await room.disconnect();
        return;
      }
      // The microphone prompt can stay open for minutes, long enough for the
      // call to drop behind it.
      if (attempt.lost) {
        detachAll();
        throw new Error("The call was disconnected before you joined.");
      }
      joinAttempt = null;

      // Deliberately does not touch `rosters` — see above
      set({
        room,
        activeChannelId: channelId,
        connecting: false,
        muted: micError !== null,
        deafened: false,
        mutedBeforeDeafen: null,
        speaking: {},
        error: micError,
      });
      refreshParticipants();

      // The SFU has accepted us, so the server's roster is about to include us
      // — unless the event saying so is lost, in which case nothing else would
      // ever ask again. Detached on purpose: joining is finished, and this is
      // a background correction that must not delay it.
      void reconcileRoster(channelId, session.identity ?? null);
    } catch (error) {
      // Disconnecting a room mid-connect rejects; nobody is waiting to hear it
      if (abandoned()) return;
      joinAttempt = null;
      if (get().room) {
        set({ connecting: false, error: "Could not leave the current call." });
        return;
      }
      console.error("Failed to join voice channel", error);
      set({
        connecting: false,
        activeChannelId: null,
        room: null,
        remoteNames: {},
        cameraOn: false,
        videos: {},
        sharing: false,
        screens: {},
        error:
          error instanceof Error ? error.message : "Could not join voice channel",
      });
      // Nothing to undo on the server: a token is not a connection, and the
      // roster is only written once LiveKit sees someone actually join.
    }
  },

  leave: async () => {
    const { room } = get();
    if (joinAttempt) {
      const pending = joinAttempt.room;
      joinAttempt = null;
      set({ connecting: false });
      if (pending) await pending.disconnect();
    } else if (!room) return;

    // Disconnecting *is* the leave. LiveKit reports it to the server, which is
    // what keeps the roster right for a refresh or a crash too.
    await room?.disconnect();
    if (get().room !== room || (joinAttempt && !room)) return;
    detachAll();
    set({
      activeChannelId: null,
      room: null,
      remoteNames: {},
      muted: false,
      deafened: false,
      mutedBeforeDeafen: null,
      // Nobody is talking in a room we are not in, and there is nothing left to
      // turn the volume down on or to watch.
      speaking: {},
      audible: [],
      cameraOn: false,
      videos: {},
      sharing: false,
      screens: {},
      // Whatever went wrong applied to the session that just ended
      error: null,
    });
  },

  toggleMute: async () => {
    const { room, muted } = get();
    if (!room) return;
    const next = !muted;
    try {
      await room.localParticipant.setMicrophoneEnabled(!next);
    } catch (error) {
      if (get().room !== room) return;
      // Unmuting is where a missing or refused microphone surfaces
      console.warn("Could not change the microphone state", error);
      set({ muted: true, error: "No microphone available." });
      return;
    }
    if (get().room !== room) return;
    // Changing it by hand replaces whatever deafening remembered. Otherwise
    // undeafening would undo a choice made after it.
    set({ muted: next, mutedBeforeDeafen: null, error: null });
  },

  toggleDeafen: async () => {
    const { room, deafened, muted, mutedBeforeDeafen } = get();
    if (!room) return;
    const next = !deafened;
    // At once: the microphone call below can take a moment.
    applyDeafen(next);
    const finishDeafen = (changes: Partial<VoiceStore>) => {
      if (get().room !== room) return;
      // Include tracks subscribed while the microphone change was pending.
      applyDeafen(next);
      set({ ...changes, deafened: next });
    };

    // Deafening also mutes, the way Discord does it: it would be rude to keep
    // talking to people you have stopped listening to.
    if (next) {
      try {
        await room.localParticipant.setMicrophoneEnabled(false);
      } catch (error) {
        if (get().room !== room) return;
        console.warn("Could not deafen", error);
        applyDeafen(false);
        set({ error: "Could not mute the microphone." });
        return;
      }
      // Remember what you had, so undeafening can hand it back. Someone who
      // was talking before they deafened is not asking to be muted afterwards
      // as well; they used one control and expect one thing to change.
      finishDeafen({ muted: true, mutedBeforeDeafen: muted });
      return;
    }

    // Undeafening. Nothing remembered (you muted or unmuted by hand while
    // deafened) means the current state is the one you chose, so leave it.
    if (mutedBeforeDeafen === null || mutedBeforeDeafen) {
      finishDeafen({ mutedBeforeDeafen: null });
      return;
    }

    try {
      await room.localParticipant.setMicrophoneEnabled(true);
    } catch (error) {
      // The microphone can have gone away while you were deafened. Restoring
      // "unmuted" then has to fail visibly rather than leave the button
      // claiming you are live when nothing is being published.
      console.warn("Could not restore the microphone", error);
      finishDeafen({
        muted: true,
        mutedBeforeDeafen: null,
        error: "No microphone available.",
      });
      return;
    }
    finishDeafen({ muted: false, mutedBeforeDeafen: null, error: null });
  },

  toggleCamera: async () => {
    const { room, cameraOn } = get();
    if (!room || !livekitModule) return;
    const { Track, VideoPresets } = livekitModule;
    const next = !cameraOn;
    try {
      // 540p rather than the 720p default. Simulcast still sends the smaller
      // layers for small tiles, and every subscriber's copy of the top layer
      // goes through one VPS's uplink.
      await room.localParticipant.setCameraEnabled(
        next,
        next ? { resolution: VideoPresets.h540.resolution } : undefined
      );
    } catch (error) {
      // No camera, a refused permission prompt, or one already in use by
      // another app. The call carries on either way.
      console.warn("Could not change the camera state", error);
      set({ cameraOn: false, error: "No camera available." });
      return;
    }
    // Our own tile is set directly rather than from events: the first time,
    // turning it on publishes, and no "unmuted" event follows a publish.
    const publication = room.localParticipant.getTrackPublication(Track.Source.Camera);
    setVideo(
      room.localParticipant.identity,
      next && publication?.track ? (publication.track as VideoTrack) : null
    );
    set({ cameraOn: next, error: null });
  },

  toggleScreenShare: async () => {
    const { room, sharing } = get();
    // One request per room at a time. The browser's picker can stay open for
    // as long as the person likes, and a second click meanwhile would start a
    // second request that settles on its own schedule and overwrites `sharing`.
    if (!room || !livekitModule || screenShareRequests.has(room)) return;
    const { Track, ScreenSharePresets } = livekitModule;
    const next = !sharing;
    screenShareRequests.add(room);
    let failure: string | null = null;
    try {
      // 1080p at 15 frames: sharp enough to read code or a document, and a
      // quarter of the frames of a 60 fps capture through the one VPS.
      // Keep tab audio without feeding the call back through system audio.
      await room.localParticipant.setScreenShareEnabled(
        next,
        next
          ? {
              audio: true,
              systemAudio: "exclude",
              resolution: ScreenSharePresets.h1080fps15.resolution,
              contentHint: "detail",
            }
          : undefined,
        next
          ? { screenShareEncoding: ScreenSharePresets.h1080fps15.encoding }
          : undefined
      );
    } catch (error) {
      // Cancelling the browser's picker lands here too, as NotAllowedError.
      // That is a choice, not a failure, so it gets no message.
      if (error instanceof DOMException && error.name === "NotAllowedError") {
        if (/permission denied by system/i.test(error.message)) {
          failure = "Your system blocks screen recording for this browser. Allow it in System Settings > Privacy & Security > Screen Recording (Screen & System Audio Recording on newer macOS versions).";
        }
      } else {
        console.warn("Could not change screen sharing", error);
        failure = next
          ? "Could not share your screen."
          : "Could not stop sharing your screen.";
      }
    } finally {
      screenShareRequests.delete(room);
    }
    // Left, or moved to another room, while the picker was open. Publishing to
    // the closed room failed and LiveKit stopped the capture (it waits up to
    // 15 s for a connection first). The session this belonged to is gone, and
    // writing to the store now would paint it onto the next one.
    if (get().room !== room) return;
    // What is actually published, not what was asked for: a failed stop is
    // still sharing, and the button and the dock must keep saying so.
    const track = room.localParticipant.getTrackPublication(
      Track.Source.ScreenShare
    )?.track;
    setScreen(room.localParticipant.identity, track ? (track as VideoTrack) : null);
    set((state) => ({
      sharing: Boolean(track),
      // A cancelled picker is a choice, so it leaves any earlier message alone
      error: failure ?? (track || !next ? null : state.error),
    }));
  },

  chooseNoiseFilter: async (noiseFilter) => {
    const { room } = get();
    set({ noiseFilter, error: null });
    persist(NOISE_FILTER_KEY, noiseFilter);
    if (room) await syncNoiseFilter(room);
  },

  setReducedNoise: async (userId, on) => {
    const reducedNoise = { ...get().reducedNoise, [userId]: on };
    set({ reducedNoise, error: null });
    persist(
      REDUCED_NOISE_KEY,
      JSON.stringify(Object.keys(reducedNoise).filter((id) => reducedNoise[id]))
    );
    await syncReducedNoise();
  },

  setOutputVolume: (volume) => {
    const next = clampVolume(volume);
    set({ outputVolume: next });
    applyVolumes();
    persist(OUTPUT_VOLUME_KEY, String(next));
  },

  setUserVolume: (userId, volume) => {
    const next = clampVolume(volume);
    const userVolumes = { ...get().userVolumes, [userId]: next };
    set({ userVolumes });
    applyVolumes();
    persist(USER_VOLUMES_KEY, JSON.stringify(userVolumes));
  },

  reset: () => {
    invalidateRosterRequests();
    joinAttempt?.room?.disconnect();
    joinAttempt = null;
    get().room?.disconnect();
    detachAll();
    set({
      rosters: {},
      activeChannelId: null,
      connecting: false,
      error: null,
      muted: false,
      deafened: false,
      mutedBeforeDeafen: null,
      speaking: {},
      audible: [],
      cameraOn: false,
      videos: {},
      sharing: false,
      screens: {},
      room: null,
      remoteNames: {},
      // `outputVolume`, `userVolumes`, `noiseFilter` and `reducedNoise` deliberately survive.
      // They are a property of this device in this room, not of the account that
      // happened to be signed in, so signing out should not reset them.
    });
  },
}));

/**
 * Presence for everyone who is not in the room. VOICE_STATE is channel
 * addressed, so it reaches every member of the voice channel whether or not
 * they are connected to its SFU room.
 */
eventBus.on(EventType.VOICE_STATE, (event: EventPayload) => {
  const metadata = event.metadata as
    | { action?: string; channel_id?: string; user_id?: string }
    | undefined;
  const channelId = metadata?.channel_id;
  const userId = metadata?.user_id;
  if (!channelId || !userId) return;

  markRosterTouched(channelId);
  useVoiceStore.setState((state) => {
    const current = state.rosters[channelId] ?? [];
    const joined = metadata.action === EventAction.VOICE_JOINED;
    const next = joined
      ? current.includes(userId)
        ? current
        : [...current, userId]
      : current.filter((id) => id !== userId);
    return { rosters: { ...state.rosters, [channelId]: next } };
  });
});

// A channel you are connected to can stop being yours: it was deleted, its guild
// was, or you were removed. Nothing in the room says so, and the token stays
// valid, so a client that did not leave would sit in a room nobody can see.
onChannels((channels) => {
  const { activeChannelId, leave } = useVoiceStore.getState();
  if (!activeChannelId) return;
  if (!channels.some((channel) => channel.id === activeChannelId)) void leave();
});

// VOICE_STATE deltas missed during a disconnect leave the roster wrong in both
// directions, so re-read the snapshot for every channel we are tracking.
onResync((snapshotApplied) => {
  if (snapshotApplied) return;
  const channelIds = Object.keys(useVoiceStore.getState().rosters);
  channelIds.forEach((channelId) => {
    void useVoiceStore.getState().fetchRoster(channelId);
  });
});

onSnapshot(({ voice_rosters }) => {
  // Overtakes any `fetchRoster` still in flight, as an event would
  invalidateRosterRequests();
  useVoiceStore.setState({ rosters: voice_rosters });
});

// Keep roster order, then include screens and anyone who could see ours.
export function callParticipants(channelId: string, state: VoiceStore) {
  const roster = state.getRoster(channelId);
  if (state.activeChannelId !== channelId) return roster;
  const ids = new Set(roster);
  for (const id of Object.keys(state.screens)) ids.add(id);
  if (state.sharing) {
    for (const id of Object.keys(state.remoteNames)) ids.add(id);
  }
  return [...ids];
}
