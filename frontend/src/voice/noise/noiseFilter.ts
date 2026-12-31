import type {
  AudioProcessorOptions,
  LocalAudioTrack,
  Track,
  TrackProcessor,
} from "livekit-client";
import runtimeUrl from "onnxruntime-web/ort-wasm-simd-threaded.wasm?url";
import modelUrl from "./fastenhancer_b_48khz.onnx?url";
import workletUrl from "./noise.worklet.ts?worker&url";
import type { NoiseWorkletMessage, NoiseWorkletOptions } from "./noise.worklet";

/** The only rate the model knows. */
const SAMPLE_RATE = 48000;

let files: Promise<NoiseWorkletOptions> | null = null;

async function download(url: string): Promise<ArrayBuffer> {
  const response = await fetch(url);
  if (!response.ok) throw new Error(`${response.status} for ${url}`);
  return response.arrayBuffer();
}

/** About 4 MB, once: the browser keeps them, and so does this page. */
function loadFiles(): Promise<NoiseWorkletOptions> {
  files ??= Promise.all([download(runtimeUrl), download(modelUrl)]).then(
    ([runtime, model]) => ({ runtime, model }),
    (error: unknown) => {
      files = null;
      throw error;
    }
  );
  return files;
}

/** The microphone goes in, `processedTrack` comes out and is what gets sent. */
class NoiseFilter implements TrackProcessor<Track.Kind.Audio, AudioProcessorOptions> {
  name = "noise-cancellation";
  processedTrack?: MediaStreamTrack;
  private context: AudioContext | null = null;
  private node: AudioWorkletNode | null = null;

  constructor(private onStopped: (reason: "slow" | "failed") => void) {}

  async init({ track }: { track: MediaStreamTrack }) {
    const processorOptions = await loadFiles();
    // Not LiveKit's own context, which runs at whatever rate the speakers do
    const context = new AudioContext({ sampleRate: SAMPLE_RATE });
    this.context = context;
    try {
      await context.audioWorklet.addModule(workletUrl);
      const node = new AudioWorkletNode(context, "noise-cancellation", {
        channelCount: 1,
        channelCountMode: "explicit",
        outputChannelCount: [1],
        processorOptions,
      });
      this.node = node;
      await new Promise<void>((resolve, reject) => {
        node.onprocessorerror = () => reject(new Error("The noise model crashed"));
        node.port.onmessage = ({ data }: MessageEvent<NoiseWorkletMessage>) =>
          data === "ready" ? resolve() : reject(new Error(`The noise model ${data}`));
      });
      node.onprocessorerror = () => this.onStopped("failed");
      node.port.onmessage = ({ data }: MessageEvent<NoiseWorkletMessage>) => {
        if (data !== "ready") this.onStopped(data);
      };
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
 * Turn the filter on or off for a microphone that is being sent.
 *
 * `left` is asked after every wait. Restarting a track opens the microphone, so
 * for a call that ended meanwhile it would switch it on with nobody in a call.
 */
export async function setNoiseFilter(
  track: LocalAudioTrack,
  on: boolean,
  left: () => boolean,
  onStopped: (reason: "slow" | "failed") => void
): Promise<void> {
  if (Boolean(track.getProcessor()) === on) return;
  const restart = async (browserFilter: boolean) => {
    if (left()) return;
    // LiveKit drops the other options when no device is named
    const deviceId = track.getSourceTrackSettings().deviceId || "default";
    await track.restartTrack({ deviceId, ...captureOptions(browserFilter) });
    if (left()) track.stop();
  };
  if (!on) {
    // LiveKit gives up halfway when the device refuses its last step, and goes
    // on sending the filter's dead track. The restart sends the microphone again
    await track.stopProcessor().catch(() => undefined);
    await restart(true);
    return;
  }
  // Before touching the microphone, so a failed download changes nothing
  await loadFiles();
  try {
    await restart(false);
    if (left()) return;
    await track.setProcessor(new NoiseFilter(onStopped));
  } catch (error) {
    await restart(true);
    throw error;
  }
  if (left()) await track.stopProcessor().catch(() => undefined);
}
