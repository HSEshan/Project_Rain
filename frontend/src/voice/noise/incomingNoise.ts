import { createNoiseNode, SAMPLE_RATE, type StopReason } from "./noiseFilter";

/** One for everybody we filter, so one audio thread and one copy of the runtime. */
let context: AudioContext | null = null;
let users = 0;

function release() {
  if (--users > 0) return;
  void context?.close();
  context = null;
}

/**
 * Take the noise out of what an audio element plays. Returns the way back.
 *
 * Only the element's source changes, so its volume, muting and output device
 * stay as they are, and the browser's echo cancellation still hears an ordinary
 * element. While the filter's context is not running (a phone call, a locked
 * screen, a page without a click yet) the element plays the plain sound.
 */
export async function filterIncoming(
  element: HTMLAudioElement,
  onStopped: (reason: StopReason) => void
): Promise<() => void> {
  const plain = element.srcObject as MediaStream;
  const audio = (context ??= new AudioContext({ sampleRate: SAMPLE_RATE }));
  users++;
  let node: AudioWorkletNode;
  try {
    node = await createNoiseNode(audio, "light", onStopped);
  } catch (error) {
    release();
    throw error;
  }
  const source = audio.createMediaStreamSource(plain);
  const output = audio.createMediaStreamDestination();
  source.connect(node).connect(output);

  // Chrome only passes a remote track on while some element plays it
  const keepAlive = new Audio();
  keepAlive.muted = true;
  keepAlive.srcObject = plain;
  void keepAlive.play().catch(() => undefined);

  const play = (stream: MediaStream) => {
    if (element.srcObject === stream) return;
    element.srcObject = stream;
    void element.play().catch(() => undefined);
  };
  const route = () => {
    const running = audio.state === "running";
    play(running ? output.stream : plain);
    if (!running && audio.state !== "closed") void audio.resume().catch(() => undefined);
  };
  audio.addEventListener("statechange", route);
  route();

  return () => {
    audio.removeEventListener("statechange", route);
    play(plain);
    keepAlive.srcObject = null;
    source.disconnect();
    node.port.postMessage("close");
    release();
  };
}
