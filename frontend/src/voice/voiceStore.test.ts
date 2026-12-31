import { MemoryRouter } from "react-router-dom";
import { Queries } from "../test/queries";
import CallDock from "./CallDock";
import { createElement } from "react";
import { act, render, screen } from "@testing-library/react";
import type { Channel } from "../shared/types";
import { useUserStore } from "../shared/userStore";
import CallBar from "./CallBar";
import VoiceChannelView from "./VoiceChannelView";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

/**
 * Screen sharing in the voice store, against a stand-in for livekit-client.
 *
 * The fake does only what the store touches: a Room whose `on` chains, a local
 * participant whose `setScreenShareEnabled` the test settles by hand (that is
 * the browser's picker), and the publication it leaves behind.
 */

type Deferred = { resolve: () => void; reject: (error: unknown) => void };

vi.mock("../shared/ConnectionDot", () => ({ default: () => null }));
vi.mock("../auth/AuthContext", () => ({
  useAuth: () => ({ getCurrentUser: () => ({ id: "me" }) }),
}));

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
  remoteParticipants = new Map([["p", { identity: "p", name: "Pat" }]]);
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
    ParticipantConnected: "joined",
    ParticipantDisconnected: "left",
    TrackSubscribed: "trackSubscribed",
    TrackUnsubscribed: "trackUnsubscribed",
    ActiveSpeakersChanged: "activeSpeakersChanged",
    TrackMuted: "trackMuted",
    TrackUnmuted: "trackUnmuted",
    LocalTrackPublished: "localTrackPublished",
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

const setNoiseFilter = vi.hoisted(() => vi.fn());
vi.mock("./noise/noiseFilter", () => ({ setNoiseFilter }));
const filterIncoming = vi.hoisted(() => vi.fn());
vi.mock("./noise/incomingNoise", () => ({ filterIncoming }));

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
  it("offers tab audio but excludes system audio", async () => {
    const { localParticipant } = await joinedRoom();
    const starting = useVoiceStore.getState().toggleScreenShare();
    localParticipant.pending[0].resolve();
    await starting;
    expect(localParticipant.setScreenShareEnabled).toHaveBeenCalledWith(
      true, expect.objectContaining({ audio: true, systemAudio: "exclude" }), expect.anything()
    );
  });

  it("explains where to allow screen recording after a system denial", async () => {
    const { localParticipant } = await joinedRoom();
    const starting = useVoiceStore.getState().toggleScreenShare();
    localParticipant.pending[0].reject(new DOMException("Permission denied by system", "NotAllowedError"));
    await starting;
    expect(useVoiceStore.getState().error).toMatch(/System Settings.*Privacy & Security.*Screen Recording/);
  });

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

it.each(["dm", "guild"])("shows missing sharers and viewers in a %s call", async (kind) => {
  const room = await joinedRoom();
  useUserStore.setState({ fetchUsers: vi.fn() });
  room.handlers.get("trackSubscribed")?.(
    { kind: "video", attach: vi.fn(), detach: vi.fn() },
    { source: SCREEN },
    room.remoteParticipants.get("p")
  );
  render(kind === "dm"
    ? createElement(CallBar, { channelId: "c1" })
    : createElement(VoiceChannelView, { channel: { id: "c1", name: "Voice" } as Channel })
  );
  expect(screen.queryByText("Pat's screen")).toBeTruthy();
  act(() => useVoiceStore.setState({ sharing: true }));
  const viewer = { identity: "v", name: "Val" };
  room.remoteParticipants.set("v", viewer);
  act(() => room.handlers.get("joined")?.(viewer));
  expect(screen.queryByText(/Val/)).toBeTruthy();
  room.remoteParticipants.delete("v");
  act(() => room.handlers.get("left")?.(viewer));
  expect(screen.queryByText(/Val/)).toBeNull();
});

it("keeps missing participants visible in the dock while sharing", async () => {
  await joinedRoom();
  useVoiceStore.setState({ sharing: true });
  render(createElement(MemoryRouter, {}, createElement(CallDock)), { wrapper: Queries });
  expect(screen.queryByText(/Pat/)).toBeTruthy();
});

describe("noise cancellation", () => {
  const microphone = { source: "microphone" };

  function withMicrophone(room: FakeRoom, isMuted = false) {
    const track = { isMuted };
    room.localParticipant.publications.set("microphone", { track });
    return track;
  }

  beforeEach(() => {
    localStorage.clear();
    setNoiseFilter.mockReset().mockResolvedValue(undefined);
    useVoiceStore.setState({ noiseFilter: "off" });
  });

  it("filters a new microphone only for someone who wants it", async () => {
    const room = await joinedRoom();
    const track = withMicrophone(room);
    room.handlers.get("localTrackPublished")?.(microphone);
    await flush();
    expect(setNoiseFilter).not.toHaveBeenCalled();

    await useVoiceStore.getState().chooseNoiseFilter("standard");
    expect(setNoiseFilter).toHaveBeenCalledTimes(1);
    expect(setNoiseFilter.mock.calls[0].slice(0, 2)).toEqual([track, "standard"]);

    room.handlers.get("localTrackPublished")?.(microphone);
    await flush();
    expect(setNoiseFilter).toHaveBeenCalledTimes(2);
  });

  it("leaves a muted microphone alone until it is unmuted", async () => {
    const room = await joinedRoom();
    const track = withMicrophone(room, true);
    await useVoiceStore.getState().chooseNoiseFilter("standard");
    expect(setNoiseFilter).not.toHaveBeenCalled();

    track.isMuted = false;
    room.handlers.get("trackUnmuted")?.(microphone, room.localParticipant);
    await flush();
    expect(setNoiseFilter).toHaveBeenCalledTimes(1);
  });

  it("tries the light model, then none, on a device that cannot keep up", async () => {
    const room = await joinedRoom();
    withMicrophone(room);
    await useVoiceStore.getState().chooseNoiseFilter("standard");
    const standardGaveUp = setNoiseFilter.mock.calls[0][3];
    standardGaveUp("slow");
    await flush();
    expect(useVoiceStore.getState().noiseFilter).toBe("light");
    expect(useVoiceStore.getState().error).toContain("switched to Light");
    expect(setNoiseFilter.mock.lastCall?.[1]).toBe("light");
    // A late word from the model that is gone changes nothing
    standardGaveUp("slow");
    expect(useVoiceStore.getState().noiseFilter).toBe("light");

    setNoiseFilter.mock.lastCall?.[3]("slow");
    await flush();
    expect(useVoiceStore.getState().noiseFilter).toBe("off");
    expect(useVoiceStore.getState().error).toContain("turned off");
    expect(localStorage.getItem("rain.voice.noiseFilter")).toBe("off");
    expect(setNoiseFilter.mock.lastCall?.[1]).toBe(null);
  });

  it("goes back to the plain microphone when the model does not load", async () => {
    const room = await joinedRoom();
    withMicrophone(room);
    setNoiseFilter.mockRejectedValueOnce(new Error("offline"));
    await useVoiceStore.getState().chooseNoiseFilter("standard");
    await flush();
    expect(useVoiceStore.getState()).toMatchObject({ noiseFilter: "off", noiseFilterBusy: false });
    // Tried again on the next visit: being offline is not a choice
    expect(localStorage.getItem("rain.voice.noiseFilter")).toBe("standard");
  });
});

describe("reducing someone else's noise", () => {
  const pat = { identity: "p", name: "Pat" };
  const stopFilter = vi.fn();

  function plays(room: FakeRoom, source = "microphone", trackSid = source) {
    const element = document.createElement("audio");
    const track = { kind: "audio", attach: () => element, detach: () => [] };
    room.handlers.get("trackSubscribed")?.(track, { source, trackSid }, pat);
    return { element, stop: () => room.handlers.get("trackUnsubscribed")?.(track, { source, trackSid }, pat) };
  }

  beforeEach(() => {
    localStorage.clear();
    stopFilter.mockReset();
    filterIncoming.mockReset().mockResolvedValue(stopFilter);
    useVoiceStore.setState({ reducedNoise: {} });
  });

  it("is off until chosen, and leaves the sound of a shared screen alone", async () => {
    const room = await joinedRoom();
    const { element } = plays(room);
    plays(room, "screen_share_audio");
    await flush();
    expect(filterIncoming).not.toHaveBeenCalled();

    await useVoiceStore.getState().setReducedNoise("p", true);
    expect(filterIncoming.mock.calls.map(([filtered]) => filtered)).toEqual([element]);
    expect(localStorage.getItem("rain.voice.reducedNoise")).toBe('["p"]');

    await useVoiceStore.getState().setReducedNoise("p", false);
    expect(stopFilter).toHaveBeenCalledTimes(1);
  });

  it("filters a person who was chosen before as soon as they are heard", async () => {
    const room = await joinedRoom();
    useVoiceStore.setState({ reducedNoise: { p: true } });
    plays(room);
    await flush();
    expect(filterIncoming).toHaveBeenCalledTimes(1);
    await useVoiceStore.getState().leave();
    expect(stopFilter).toHaveBeenCalledTimes(1);
  });

  it("stops a filter that was ready only after the person left", async () => {
    const room = await joinedRoom();
    const audio = plays(room);
    let ready: (stop: () => void) => void = () => {};
    filterIncoming.mockReturnValueOnce(new Promise((resolve) => (ready = resolve)));
    const choosing = useVoiceStore.getState().setReducedNoise("p", true);
    await flush();
    audio.stop();
    ready(stopFilter);
    await choosing;
    expect(stopFilter).toHaveBeenCalledTimes(1);
  });

  it("goes back to the plain sound, and says so, when the device cannot keep up", async () => {
    const room = await joinedRoom();
    plays(room);
    await useVoiceStore.getState().setReducedNoise("p", true);
    filterIncoming.mock.calls[0][1]("slow");
    expect(stopFilter).toHaveBeenCalledTimes(1);
    expect(useVoiceStore.getState().reducedNoise.p).toBe(false);
    expect(useVoiceStore.getState().error).toContain("could not keep up");
  });
});
