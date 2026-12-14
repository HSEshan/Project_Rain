import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/**
 * Screen sharing in the voice store, against a stand-in for livekit-client.
 *
 * The fake does only what the store touches: a Room whose `on` chains, a local
 * participant whose `setScreenShareEnabled` the test settles by hand (that is
 * the browser's picker), and the publication it leaves behind.
 */

type Deferred = { resolve: () => void; reject: (error: unknown) => void };

const SCREEN = "screen_share";

class FakeLocalParticipant {
  identity = "me";
  publications = new Map<string, { track: object }>();
  pending: Deferred[] = [];
  setMicrophoneEnabled = vi.fn(async () => undefined);
  setScreenShareEnabled = vi.fn(
    () =>
      new Promise<void>((resolve, reject) => {
        this.pending.push({ resolve, reject });
      })
  );
  getTrackPublication(source: string) {
    return this.publications.get(source);
  }
}

class FakeRoom {
  static last: FakeRoom | null = null;
  handlers = new Map<string, (...args: unknown[]) => void>();
  localParticipant = new FakeLocalParticipant();
  constructor() {
    FakeRoom.last = this;
  }
  on(event: string, handler: (...args: unknown[]) => void) {
    this.handlers.set(event, handler);
    return this;
  }
  connect = vi.fn(async () => undefined);
  disconnect = vi.fn(async () => {
    this.handlers.get("disconnected")?.();
  });
}

vi.mock("livekit-client", () => ({
  Room: FakeRoom,
  RoomEvent: {
    TrackSubscribed: "trackSubscribed",
    TrackUnsubscribed: "trackUnsubscribed",
    ActiveSpeakersChanged: "activeSpeakersChanged",
    TrackMuted: "trackMuted",
    TrackUnmuted: "trackUnmuted",
    LocalTrackUnpublished: "localTrackUnpublished",
    Disconnected: "disconnected",
  },
  Track: {
    Source: {
      Camera: "camera",
      Microphone: "microphone",
      ScreenShare: SCREEN,
      ScreenShareAudio: "screen_share_audio",
    },
    Kind: { Audio: "audio", Video: "video" },
  },
  ScreenSharePresets: { h1080fps15: { resolution: {}, encoding: {} } },
  VideoPresets: { h540: { resolution: {} } },
}));

vi.mock("./apiClient", () => ({
  joinVoiceChannel: vi.fn(async (channelId: string) => ({
    room: channelId,
    token: "token",
    url_path: "/livekit",
    identity: "me",
    participants: [],
  })),
  getVoiceParticipants: vi.fn(async () => []),
  livekitUrl: (path: string) => path,
}));

const { useVoiceStore } = await import("./voiceStore");

async function joinedRoom(channelId = "c1"): Promise<FakeRoom> {
  await useVoiceStore.getState().join(channelId);
  const room = FakeRoom.last;
  if (!room) throw new Error("join did not create a room");
  return room;
}

/** Let the store's awaits run after a picker settles. */
const flush = () => new Promise((resolve) => setTimeout(resolve, 0));

beforeEach(() => {
  vi.spyOn(console, "warn").mockImplementation(() => undefined);
  useVoiceStore.getState().reset();
});

afterEach(() => {
  useVoiceStore.getState().reset();
});

describe("toggleScreenShare", () => {
  it("shows our screen once it is published, and clears it on stop", async () => {
    const room = await joinedRoom();
    const local = room.localParticipant;
    const track = { kind: "video" };

    const starting = useVoiceStore.getState().toggleScreenShare();
    local.publications.set(SCREEN, { track });
    local.pending[0].resolve();
    await starting;

    expect(useVoiceStore.getState().sharing).toBe(true);
    expect(useVoiceStore.getState().screens.me).toBe(track);

    const stopping = useVoiceStore.getState().toggleScreenShare();
    expect(local.setScreenShareEnabled).toHaveBeenLastCalledWith(false, undefined, undefined);
    local.publications.delete(SCREEN);
    local.pending[1].resolve();
    await stopping;

    expect(useVoiceStore.getState().sharing).toBe(false);
    expect(useVoiceStore.getState().screens.me).toBeUndefined();
  });

  it("ignores a second click while the picker is open", async () => {
    const room = await joinedRoom();
    const local = room.localParticipant;

    const first = useVoiceStore.getState().toggleScreenShare();
    await useVoiceStore.getState().toggleScreenShare();
    expect(local.setScreenShareEnabled).toHaveBeenCalledTimes(1);

    // Cancelling the picker is a choice: not sharing, and no message
    local.pending[0].reject(new DOMException("cancelled", "NotAllowedError"));
    await first;
    expect(useVoiceStore.getState().sharing).toBe(false);
    expect(useVoiceStore.getState().error).toBeNull();

    // And the button works again afterwards
    void useVoiceStore.getState().toggleScreenShare();
    expect(local.setScreenShareEnabled).toHaveBeenCalledTimes(2);
  });

  it("keeps saying we are sharing when stopping fails", async () => {
    const room = await joinedRoom();
    const local = room.localParticipant;
    const track = { kind: "video" };

    const starting = useVoiceStore.getState().toggleScreenShare();
    local.publications.set(SCREEN, { track });
    local.pending[0].resolve();
    await starting;

    const stopping = useVoiceStore.getState().toggleScreenShare();
    local.pending[1].reject(new Error("signal lost"));
    await stopping;

    expect(useVoiceStore.getState().sharing).toBe(true);
    expect(useVoiceStore.getState().screens.me).toBe(track);
    expect(useVoiceStore.getState().error).toBe("Could not stop sharing your screen.");
  });

  it("writes nothing to the store after leaving with the picker open", async () => {
    const room = await joinedRoom();
    const local = room.localParticipant;

    const starting = useVoiceStore.getState().toggleScreenShare();
    await useVoiceStore.getState().leave();
    // Publishing to the closed room fails once a screen is picked
    local.pending[0].reject(new Error("engine not connected"));
    await starting;

    expect(useVoiceStore.getState().error).toBeNull();
    expect(useVoiceStore.getState().sharing).toBe(false);
  });

  it("does not paint the old room's result onto the next room", async () => {
    const first = await joinedRoom("c1");
    const starting = useVoiceStore.getState().toggleScreenShare();

    const second = await joinedRoom("c2");
    expect(second).not.toBe(first);
    // The old room's capture somehow published (it cannot, but nothing here
    // should trust that) and the picker settles late
    first.localParticipant.publications.set(SCREEN, { track: { kind: "video" } });
    first.localParticipant.pending[0].resolve();
    await starting;
    await flush();

    expect(useVoiceStore.getState().activeChannelId).toBe("c2");
    expect(useVoiceStore.getState().sharing).toBe(false);
    expect(useVoiceStore.getState().screens).toEqual({});
  });
});
