import { beforeEach, expect, it, vi } from "vitest";

const node = { connect: vi.fn((next: unknown) => next), port: { postMessage: vi.fn() } };
const createNoiseNode = vi.hoisted(() => vi.fn());
vi.mock("./noiseFilter", () => ({ createNoiseNode, SAMPLE_RATE: 48000 }));

import { filterIncoming } from "./incomingNoise";

const filtered = { filtered: true };
let contexts: FakeContext[] = [];
class FakeContext extends EventTarget {
  state = "running";
  resume = vi.fn(async () => undefined);
  close = vi.fn(async () => undefined);
  constructor() {
    super();
    contexts.push(this);
  }
  createMediaStreamSource = () => ({ connect: (next: unknown) => next, disconnect: vi.fn() });
  createMediaStreamDestination = () => ({ stream: filtered });
  becomes(state: string) {
    this.state = state;
    this.dispatchEvent(new Event("statechange"));
  }
}

function playing() {
  const element = document.createElement("audio");
  const plain = {};
  Object.defineProperty(element, "srcObject", { value: plain, writable: true });
  return { element, plain };
}

beforeEach(() => {
  contexts = [];
  createNoiseNode.mockReset().mockResolvedValue(node);
  vi.stubGlobal("AudioContext", FakeContext);
  vi.spyOn(HTMLMediaElement.prototype, "play").mockResolvedValue(undefined);
});

it("plays the plain sound whenever the filter's context is not running", async () => {
  const { element, plain } = playing();
  const stop = await filterIncoming(element, vi.fn());
  expect(element.srcObject).toBe(filtered);
  contexts[0].becomes("interrupted");
  expect(element.srcObject).toBe(plain);
  expect(contexts[0].resume).toHaveBeenCalled();
  contexts[0].becomes("running");
  expect(element.srcObject).toBe(filtered);
  stop();
  expect(element.srcObject).toBe(plain);
});

it("releases the worklet and context if the stream loses its audio track", async () => {
  const loading = filterIncoming(playing().element, vi.fn());
  vi.spyOn(contexts[0], "createMediaStreamSource").mockImplementation(() => {
    throw new DOMException("No audio tracks", "InvalidStateError");
  });
  node.port.postMessage.mockClear();
  await expect(loading).rejects.toThrow("No audio tracks");
  expect(contexts[0].close).toHaveBeenCalledOnce();
  expect(node.port.postMessage).toHaveBeenCalledWith("close");
});

it("leaves a recycled audio element alone when loading finishes after detach", async () => {
  const { element } = playing();
  vi.mocked(element.play).mockClear();
  const loading = filterIncoming(element, vi.fn());
  const replacement = {} as MediaStream;
  element.srcObject = replacement;
  const stop = await loading;
  stop();
  expect(element.srcObject).toBe(replacement);
  expect(element.play).not.toHaveBeenCalled();
  expect(contexts[0].close).toHaveBeenCalledOnce();
});

it("shares one context, and closes it after the last person", async () => {
  const stopFirst = await filterIncoming(playing().element, vi.fn());
  const stopSecond = await filterIncoming(playing().element, vi.fn());
  createNoiseNode.mockRejectedValueOnce(new Error("offline"));
  await expect(filterIncoming(playing().element, vi.fn())).rejects.toThrow("offline");
  expect(contexts).toHaveLength(1);
  stopFirst();
  expect(contexts[0].close).not.toHaveBeenCalled();
  stopSecond();
  expect(contexts[0].close).toHaveBeenCalledTimes(1);
});
