import type { LocalAudioTrack } from "livekit-client";
import { beforeEach, expect, it, vi } from "vitest";
import { setNoiseFilter } from "./noiseFilter";

function fakeTrack() {
  let processor: unknown;
  return {
    isMuted: false,
    getProcessor: () => processor,
    getSourceTrackSettings: () => ({ deviceId: "headset" }),
    restartTrack: vi.fn(async () => undefined),
    setProcessor: vi.fn(async (next: unknown) => {
      processor = next;
    }),
    stopProcessor: vi.fn(async () => {
      processor = undefined;
    }),
    stop: vi.fn(),
  };
}
const asTrack = (track: ReturnType<typeof fakeTrack>) => track as unknown as LocalAudioTrack;
const browserFilter = (on: boolean) =>
  expect.objectContaining({ deviceId: "headset", noiseSuppression: on, voiceIsolation: on });
const inCall = () => false;

beforeEach(() => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(new ArrayBuffer(8))));
});

// First, while no files are kept from an earlier test
it("does not touch the microphone when the model cannot be downloaded", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(null, { status: 502 })));
  const track = fakeTrack();
  await expect(setNoiseFilter(asTrack(track), "standard", inCall, vi.fn())).rejects.toThrow("502");
  expect(track.restartTrack).not.toHaveBeenCalled();
});

it("defers microphone restart if muted while loading the model", async () => {
  const track = fakeTrack();
  const loading = setNoiseFilter(asTrack(track), "light", inCall, vi.fn());
  track.isMuted = true;
  await loading;
  expect(track.restartTrack).not.toHaveBeenCalled();
  expect(track.setProcessor).not.toHaveBeenCalled();
});

it("never runs together with the browser's own filter", async () => {
  const track = fakeTrack();
  await setNoiseFilter(asTrack(track), "standard", inCall, vi.fn());
  expect(track.restartTrack.mock.lastCall).toEqual([browserFilter(false)]);
  expect(track.setProcessor).toHaveBeenCalledTimes(1);

  await setNoiseFilter(asTrack(track), null, inCall, vi.fn());
  expect(track.stopProcessor).toHaveBeenCalledTimes(1);
  expect(track.restartTrack.mock.lastCall).toEqual([browserFilter(true)]);
});

it("gives the browser's filter back when the model does not start", async () => {
  const track = fakeTrack();
  track.setProcessor.mockRejectedValueOnce(new Error("crashed"));
  await expect(setNoiseFilter(asTrack(track), "standard", inCall, vi.fn())).rejects.toThrow("crashed");
  expect(track.restartTrack.mock.lastCall).toEqual([browserFilter(true)]);
});

it("closes the microphone again when the call ended meanwhile", async () => {
  const track = fakeTrack();
  let left = false;
  track.restartTrack.mockImplementationOnce(async () => {
    left = true;
    return undefined;
  });
  await setNoiseFilter(asTrack(track), "standard", () => left, vi.fn());
  expect(track.stop).toHaveBeenCalledTimes(1);
  expect(track.setProcessor).not.toHaveBeenCalled();
});

it("sends the plain microphone again when LiveKit cannot stop the filter", async () => {
  const track = fakeTrack();
  await setNoiseFilter(asTrack(track), "standard", inCall, vi.fn());
  track.stopProcessor.mockRejectedValueOnce(new Error("Cannot satisfy constraints"));
  await setNoiseFilter(asTrack(track), null, inCall, vi.fn());
  expect(track.restartTrack.mock.lastCall).toEqual([browserFilter(true)]);
});

it("changes models without sending a dead track in between", async () => {
  const track = fakeTrack();
  await setNoiseFilter(asTrack(track), "standard", inCall, vi.fn());
  track.stopProcessor.mockImplementationOnce(async () => {
    throw new Error("Cannot satisfy constraints");
  });
  await setNoiseFilter(asTrack(track), "light", inCall, vi.fn());
  expect(track.restartTrack.mock.lastCall).toEqual([browserFilter(false)]);
  expect(track.setProcessor.mock.lastCall?.[0]).toMatchObject({ model: "light" });

  await setNoiseFilter(asTrack(track), "light", inCall, vi.fn());
  expect(track.setProcessor).toHaveBeenCalledTimes(2);
});
