import type {
  AudioProcessorOptions,
  LocalAudioTrack,
  Track,
  TrackProcessor,
} from "livekit-client";
import runtimeUrl from "onnxruntime-web/ort-wasm-simd-threaded.wasm?url";
import standardUrl from "./fastenhancer_b_48khz.onnx?url";
import lightUrl from "./fastenhancer_t_48khz.onnx?url";
import workletUrl from "./noise.worklet.ts?worker&url";
import type { NoiseWorkletMessage, NoiseWorkletOptions } from "./noise.worklet";

/** The only rate the model knows. */
export const SAMPLE_RATE = 48000;

export type StopReason = "slow" | "failed";

/** Light needs half the processing power of standard and lets a little more through. */
export type NoiseModel = "light" | "standard";
const MODEL_URLS: Record<NoiseModel, string> = { light: lightUrl, standard: standardUrl };

const downloads = new Map<string, Promise<ArrayBuffer>>();

/** Kept by this page as well as by the browser, except a failed one. */
function download(url: string): Promise<ArrayBuffer> {
  let file = downloads.get(url);
  if (!file) {
    file = fetch(url).then((response) => {
      if (!response.ok) throw new Error(`${response.status} for ${url}`);
      return response.arrayBuffer();
    });
    file.catch(() => downloads.delete(url));
    downloads.set(url, file);
  }
  return file;
}

/** About 4 MB the first time, nearly all of it the runtime both models share. */
async function loadFiles(name: NoiseModel): Promise<NoiseWorkletOptions> {
  const [runtime, model] = await Promise.all([download(runtimeUrl), download(MODEL_URLS[name])]);
  return { runtime, model };
}

/** A node that is ready to filter. `onStopped`: it only passes sound on now. */
export async function createNoiseNode(
  context: AudioContext,
  model: NoiseModel,
  onStopped: (reason: StopReason) => void
): Promise<AudioWorkletNode> {
  const processorOptions = await loadFiles(model);
  await context.audioWorklet.addModule(workletUrl);
  const node = new AudioWorkletNode(context, "noise-cancellation", {
    channelCount: 1,
    channelCountMode: "explicit",
    outputChannelCount: [1],
    processorOptions,
  });
  await new Promise<void>((resolve, reject) => {
    node.onprocessorerror = () => reject(new Error("The noise model crashed"));
    node.port.onmessage = ({ data }: MessageEvent<NoiseWorkletMessage>) =>
      data === "ready" ? resolve() : reject(new Error(`The noise model ${data}`));
  });
  node.onprocessorerror = () => onStopped("failed");
  node.port.onmessage = ({ data }: MessageEvent<NoiseWorkletMessage>) => {
    if (data !== "ready") onStopped(data);
  };
  return node;
}

/** The microphone goes in, `processedTrack` comes out and is what gets sent. */
class NoiseFilter implements TrackProcessor<Track.Kind.Audio, AudioProcessorOptions> {
  name = "noise-cancellation";
  processedTrack?: MediaStreamTrack;
  private context: AudioContext | null = null;
  private node: AudioWorkletNode | null = null;

  constructor(readonly model: NoiseModel, private onStopped: (reason: StopReason) => void) {}

  async init({ track }: { track: MediaStreamTrack }) {
    // Not LiveKit's own context, which runs at whatever rate the speakers do
    const context = new AudioContext({ sampleRate: SAMPLE_RATE });
    this.context = context;
    try {
      const node = await createNoiseNode(context, this.model, this.onStopped);
      this.node = node;
      const output = context.createMediaStreamDestination();
      context.createMediaStreamSource(new MediaStream([track])).connect(node).connect(output);
      await context.resume();
      this.processedTrack = output.stream.getAudioTracks()[0];
    } catch (error) {
      await this.destroy();
      throw error;
    }
  }

  async restart(options: { track: MediaStreamTrack }) {
    await this.destroy();
    await this.init(options);
  }

  async destroy() {
    this.node?.port.postMessage("close");
    this.node = null;
    this.processedTrack = undefined;
    const context = this.context;
    this.context = null;
    await context?.close();
  }
}

/**
 * The browser has a noise filter of its own. Only one of the two may be on:
 * cleaning a voice twice is what makes it sound like it is under water.
 */
const captureOptions = (browserFilter: boolean) => ({
  echoCancellation: true,
  autoGainControl: true,
  noiseSuppression: browserFilter,
  voiceIsolation: browserFilter,
});

/**
 * Put a filter on a microphone that is being sent, or take it off (null).
 *
 * `left` is asked after every wait. Restarting a track opens the microphone, so
 * for a call that ended meanwhile it would switch it on with nobody in a call.
 */
export async function setNoiseFilter(
  track: LocalAudioTrack,
  model: NoiseModel | null,
  left: () => boolean,
  onStopped: (reason: StopReason) => void
): Promise<void> {
  const current = track.getProcessor() as NoiseFilter | undefined;
  if ((current?.model ?? null) === model) return;
  const restart = async (browserFilter: boolean) => {
    if (left()) return;
    // LiveKit drops the other options when no device is named
    const deviceId = track.getSourceTrackSettings().deviceId || "default";
    await track.restartTrack({ deviceId, ...captureOptions(browserFilter) });
    if (left()) track.stop();
  };
  // Before touching the microphone, so a failed download changes nothing
  if (model) await loadFiles(model);
  // Unmuting will sync the chosen model again.
  if (left() || track.isMuted) return;
  // LiveKit gives up halfway when the device refuses its last step, and goes on
  // sending the filter's dead track. The restart sends the microphone again
  if (current) await track.stopProcessor().catch(() => undefined);
  if (!model) return restart(true);
  try {
    await restart(false);
    if (left()) return;
    await track.setProcessor(new NoiseFilter(model, onStopped));
  } catch (error) {
    await restart(true);
    throw error;
  }
  if (left()) await track.stopProcessor().catch(() => undefined);
}
