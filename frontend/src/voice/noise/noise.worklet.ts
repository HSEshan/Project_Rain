import "./workletGlobals";
import { env, InferenceSession, Tensor } from "onnxruntime-web/wasm";

/**
 * Noise cancellation on the audio thread: FastEnhancer at 48 kHz, size T for
 * "light" and B for "standard".
 *
 * On this thread rather than in a worker, so a busy page cannot make the voice
 * stutter. Both take 512 samples at a time (10.7 ms), need about 1 ms for
 * them on a desktop, and its answer is played while the next 512 come in.
 *
 * Until the model is ready, and after any failure, the microphone passes
 * through untouched: a noisy voice is better than none.
 */
declare class AudioWorkletProcessor {
  readonly port: MessagePort;
}
/** Seconds of audio this thread has rendered. */
declare const currentTime: number;
declare function registerProcessor(name: string, processor: unknown): void;

export type NoiseWorkletOptions = { runtime: ArrayBuffer; model: ArrayBuffer };
export type NoiseWorkletMessage = "ready" | "slow" | "failed";

const FRAME = 512;
/**
 * A quiet frame is below -60 dBFS. After two seconds of those the model rests:
 * most people in a call are silent. Two, so that it is still awake for the next
 * click after a pause.
 */
const QUIET_POWER = 1e-6;
const AWAKE_FRAMES = Math.round((2 * 48000) / FRAME);
/**
 * Everybody filtered here shares this thread, so they share its time. When they
 * use too much, whoever notices stops, and the rest is judged again. Over three
 * seconds, because `Date.now` is too coarse for one frame.
 */
const SPEED_WINDOW = 3;
const MAX_LOAD = 0.5;
let spentMs = 0;
let countedFrom = 0;

/** The runtime refuses a second start while the first is still going on. */
let starting: Promise<unknown> = Promise.resolve();

class NoiseProcessor extends AudioWorkletProcessor {
  private session: InferenceSession | null = null;
  private feeds: Record<string, Tensor> = {};
  private input = new Float32Array(FRAME);
  private output: Float32Array = new Float32Array(FRAME);
  private position = 0;
  private busy = false;
  private closed = false;
  private quietFrames = 0;

  constructor(options: { processorOptions: NoiseWorkletOptions }) {
    super();
    this.port.onmessage = () => {
      this.closed = true;
      this.stop();
    };
    this.load(options.processorOptions).catch(() => this.stop("failed"));
  }

  private async load({ runtime, model }: NoiseWorkletOptions) {
    env.wasm.numThreads = 1;
    env.wasm.wasmBinary = runtime;
    const created = starting.then(() =>
      InferenceSession.create(new Uint8Array(model), { executionProviders: ["wasm"] })
    );
    starting = created.catch(() => undefined);
    const session = await created;
    if (this.closed) return void session.release();
    for (const input of session.inputMetadata) {
      if (!input.isTensor) continue;
      const shape = input.shape as number[];
      const size = shape.reduce((product, length) => product * length, 1);
      this.feeds[input.name] = new Tensor("float32", new Float32Array(size), shape);
    }
    this.session = session;
    this.tell("ready");
  }

  private tell(message: NoiseWorkletMessage) {
    this.port.postMessage(message);
  }

  private stop(reason?: NoiseWorkletMessage) {
    void this.session?.release();
    this.session = null;
    if (reason) this.tell(reason);
  }

  private async clean(session: InferenceSession) {
    // The last frame is still being worked on, so this one is skipped
    if (this.busy) return;
    this.busy = true;
    const started = Date.now();
    try {
      this.feeds.wav_in = new Tensor("float32", this.input.slice(), [1, FRAME]);
      const { wav_out, ...memory } = await session.run(this.feeds);
      this.output = wav_out.data as Float32Array;
      // What it remembers of the sound so far goes back in with the next frame
      for (const name in memory) {
        this.feeds[name.replace("_out_", "_in_")] = memory[name] as Tensor;
      }
    } catch {
      if (this.session) this.stop("failed");
      return;
    } finally {
      this.busy = false;
    }
    spentMs += Date.now() - started;
    const seconds = currentTime - countedFrom;
    if (seconds < SPEED_WINDOW) return;
    if (spentMs > seconds * 1000 * MAX_LOAD) this.stop("slow");
    countedFrom = currentTime;
    spentMs = 0;
  }

  private resting(): boolean {
    let power = 0;
    for (const sample of this.input) power += sample * sample;
    this.quietFrames = power / FRAME < QUIET_POWER ? this.quietFrames + 1 : 0;
    return this.quietFrames > AWAKE_FRAMES;
  }

  process([input]: Float32Array[][], [output]: Float32Array[][]) {
    const heard = input[0];
    const played = output[0];
    if (!heard || !played) return !this.closed;
    if (!this.session) {
      played.set(heard);
      return !this.closed;
    }
    played.set(this.output.subarray(this.position, this.position + played.length));
    this.input.set(heard, this.position);
    this.position += heard.length;
    if (this.position === FRAME) {
      this.position = 0;
      if (this.resting()) this.output = this.input.slice();
      else void this.clean(this.session);
    }
    return true;
  }
}

registerProcessor("noise-cancellation", NoiseProcessor);
