import { beforeEach, expect, it, vi } from "vitest";

/**
 * Joining a call while something else ends it, against a stand-in for
 * livekit-client. `connect` and the microphone prompt settle when the test says.
 */
const rtc = vi.hoisted(() => ({
  participants: [] as string[],
  rooms: [] as {
    connected: () => void;
    micReady: () => void;
    mic: ReturnType<typeof vi.fn>;
    disconnect: ReturnType<typeof vi.fn>;
    audio: () => HTMLAudioElement;
    audioGone: () => void;
    cameraMuted: (muted: boolean) => void;
    drop: () => void;
  }[],
}));
vi.mock("../shared/channelStore", () => ({ useChannelStore: { subscribe: vi.fn() } }));
vi.mock("./apiClient", () => ({
  joinVoiceChannel: async () => ({ participants: rtc.participants, url_path: "", token: "" }),
  livekitUrl: () => "",
  getVoiceParticipants: async () => rtc.participants,
}));
vi.mock("livekit-client", () => ({
  RoomEvent: {
    Disconnected: "disconnected", TrackSubscribed: "subscribed",
    TrackUnsubscribed: "unsubscribed", TrackMuted: "muted", TrackUnmuted: "unmuted",
  },
  Track: { Kind: { Audio: "audio", Video: "video" }, Source: { Camera: "camera" } },
  Room: class {
    handlers = new Map<string, (...args: unknown[]) => void>();
    connected = () => {};
    micReady = () => {};
    mic = vi.fn(() => new Promise<void>((resolve) => (this.micReady = resolve)));
    localParticipant = { setMicrophoneEnabled: this.mic };
    disconnect = vi.fn(async () => {});
    constructor() {
      rtc.rooms.push(this);
    }
    on(event: string, handler: () => void) {
      this.handlers.set(event, handler);
      return this;
    }
    connect = () => new Promise<void>((resolve) => (this.connected = resolve));
    audio = () => {
      const element = document.createElement("audio");
      this.handlers.get("subscribed")?.(
        { kind: "audio", attach: () => element }, { trackSid: "mic" }, { identity: "peer" }
      );
      return element;
    };
    audioGone = () => {
      this.handlers.get("unsubscribed")?.(
        { kind: "audio", detach: () => [] }, { trackSid: "mic" }, { identity: "peer" }
      );
    };
    cameraMuted = (muted: boolean) => {
      this.handlers.get(muted ? "muted" : "unmuted")?.(
        { source: "camera", track: {} }, { identity: "peer" }
      );
    };
    drop = () => this.handlers.get("disconnected")?.();
  },
}));

import { applySnapshot } from "../shared/snapshot";
import { useVoiceStore } from "./voiceStore";

const store = useVoiceStore.getState;

async function startJoin(channelId: string) {
  const index = rtc.rooms.length;
  const done = store().join(channelId);
  await vi.waitFor(() => expect(rtc.rooms.length).toBe(index + 1));
  return { done, room: rtc.rooms[index] };
}

async function untilMicPrompt(room: (typeof rtc.rooms)[number]) {
  room.connected();
  await vi.waitFor(() => expect(room.mic).toHaveBeenCalled());
}

beforeEach(() => {
  store().reset();
  rtc.rooms.length = 0;
  rtc.participants = [];
});

it("joins once the microphone is settled", async () => {
  const { done, room } = await startJoin("a");
  await untilMicPrompt(room);
  room.micReady();
  await done;
  expect(store()).toMatchObject({ activeChannelId: "a", connecting: false, error: null });
  room.drop();
  expect(store().activeChannelId).toBeNull();
});

it("never opens the microphone for someone who signed out while connecting", async () => {
  const { done, room } = await startJoin("a");
  store().reset();
  expect(room.disconnect).toHaveBeenCalled();
  room.connected();
  await done;
  expect(room.mic).not.toHaveBeenCalled();
  expect(store()).toMatchObject({ activeChannelId: null, connecting: false, error: null });
});

it("leaves the call if the sign-out came during the microphone prompt", async () => {
  const { done, room } = await startJoin("a");
  await untilMicPrompt(room);
  store().reset();
  room.disconnect.mockClear();
  room.micReady();
  await done;
  expect(room.disconnect).toHaveBeenCalled();
  expect(store().activeChannelId).toBeNull();
});

it("does not let an abandoned join disturb the one after it", async () => {
  const old = await startJoin("a");
  store().reset();
  const next = await startJoin("b");
  old.room.connected();
  await old.done;
  expect(store().connecting).toBe(true);
  await untilMicPrompt(next.room);
  next.room.micReady();
  await next.done;
  expect(store().activeChannelId).toBe("b");
});

it("says so when the call drops behind the microphone prompt, and can rejoin", async () => {
  vi.spyOn(console, "error").mockImplementation(() => {});
  const { done, room } = await startJoin("a");
  await untilMicPrompt(room);
  room.drop();
  room.micReady();
  await done;
  expect(store()).toMatchObject({ activeChannelId: null, connecting: false });
  expect(store().error).toMatch(/disconnected/);
  await startJoin("a");
});

async function joined(id: string) {
  const { done, room } = await startJoin(id);
  await untilMicPrompt(room);
  room.micReady();
  await done;
  return room;
}

it("cancels a switch when sign-out interrupts the old disconnect", async () => {
  const room = await joined("a");
  let finish!: () => void;
  room.disconnect.mockImplementationOnce(() => new Promise<void>(resolve => { finish = resolve; }));
  const switching = store().join("b");
  store().reset();
  finish();
  await Promise.resolve();
  await Promise.resolve();
  expect(store().connecting).toBe(false);
  await switching;
  expect(rtc.rooms).toHaveLength(1);
});

it("ignores the old room's mute result after switching", async () => {
  const room = await joined("a");
  const pending = store().toggleMute();
  await joined("b");
  room.micReady();
  await pending;
  expect(store().muted).toBe(false);
});

it("deafens audio subscribed while microphone mute is pending", async () => {
  const room = await joined("a");
  const pending = store().toggleDeafen();
  const audio = room.audio();
  expect(audio.muted).toBe(true);
  room.micReady();
  await pending;
  expect(audio.muted).toBe(true);
});

it("silences the call at once when deafening, and gives it back if the microphone refuses", async () => {
  const room = await joined("a");
  const audio = room.audio();
  const pending = store().toggleDeafen();
  expect(audio.muted).toBe(true);
  room.micReady();
  await pending;
  const restore = store().toggleDeafen();
  expect(audio.muted).toBe(false);
  room.micReady();
  await restore;

  room.mic.mockRejectedValueOnce(new Error("stuck"));
  await store().toggleDeafen();
  expect(audio.muted).toBe(false);
  expect(store().deafened).toBe(false);
  expect(store().error).toBe("Could not mute the microphone.");
});

it("removes the audio of someone who left, even when LiveKit detached it first", async () => {
  const room = await joined("a");
  const audio = room.audio();
  expect(audio.isConnected).toBe(true);
  room.audioGone();
  expect(audio.isConnected).toBe(false);
});

it("plays new room audio after a deafened room drops", async () => {
  const room = await joined("a");
  const pending = store().toggleDeafen();
  room.micReady();
  await pending;
  room.drop();
  const next = await startJoin("b");
  await untilMicPrompt(next.room);
  const audio = next.room.audio();
  next.room.micReady();
  await next.done;
  expect(audio.muted).toBe(false);
});

it("keeps a newer READY roster received while joining", async () => {
  const pending = store().join("a");
  applySnapshot({ channels: [], participants: {}, read_states: [], voice_rosters: { a: ["peer"] } });
  await vi.waitFor(() => expect(rtc.rooms).toHaveLength(1));
  await untilMicPrompt(rtc.rooms[0]);
  rtc.rooms[0].micReady();
  await pending;
  expect(store().getRoster("a")).toEqual(["peer"]);
});

it("tracks remote camera changes behind the microphone prompt", async () => {
  const { done, room } = await startJoin("a");
  await untilMicPrompt(room);
  room.cameraMuted(false);
  room.micReady();
  await done;
  expect(store().videos.peer).toBeDefined();
});

it("accepts the join roster when an older mount fetch finishes first", async () => {
  const fetch = store().fetchRoster("a");
  rtc.participants = ["peer"];
  await joined("a");
  await fetch;
  expect(store().getRoster("a")).toEqual(["peer"]);
});

it("clears a call error when disconnect emits before leave resolves", async () => {
  const room = await joined("a");
  useVoiceStore.setState({ error: "No microphone available." });
  room.disconnect.mockImplementationOnce(async () => room.drop());
  await store().leave();
  expect(store().error).toBeNull();
});

it.each(["reset", "READY"])("drops requests for channels removed by %s", async (reason) => {
  rtc.participants = ["peer"];
  const pending = store().fetchRoster("a");
  if (reason === "reset") store().reset();
  else applySnapshot({ channels: [], participants: {}, read_states: [], voice_rosters: {} });
  await pending;
  expect(store().rosters).toEqual({});
});
