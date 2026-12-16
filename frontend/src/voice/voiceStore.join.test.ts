import { beforeEach, expect, it, vi } from "vitest";

/**
 * Joining a call while something else ends it, against a stand-in for
 * livekit-client. `connect` and the microphone prompt settle when the test says.
 */
const rtc = vi.hoisted(() => ({
  rooms: [] as {
    connected: () => void;
    micReady: () => void;
    mic: ReturnType<typeof vi.fn>;
    disconnect: ReturnType<typeof vi.fn>;
    drop: () => void;
  }[],
}));
vi.mock("../shared/channelStore", () => ({ useChannelStore: { subscribe: vi.fn() } }));
vi.mock("./apiClient", () => ({
  joinVoiceChannel: async () => ({ participants: [], url_path: "", token: "" }),
  livekitUrl: () => "",
  getVoiceParticipants: async () => [],
}));
vi.mock("livekit-client", () => ({
  RoomEvent: { Disconnected: "disconnected" },
  Room: class {
    handlers = new Map<string, () => void>();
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
    drop = () => this.handlers.get("disconnected")?.();
  },
}));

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
