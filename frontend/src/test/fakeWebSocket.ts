/**
 * A WebSocket the test drives by hand.
 *
 * Nothing connects anywhere. Each `new WebSocket(url)` is recorded in
 * `FakeWebSocket.instances`, and the test plays the server's part with
 * `serverOpen`, `serverMessage` and `serverClose`. A client-side `close()`
 * reports its `onclose` on a microtask, like a browser does later rather than
 * synchronously, and reads the handler at that moment, so a handler detached
 * before `close()` (the provider's unmount cleanup) is never called.
 */
export class FakeWebSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  static instances: FakeWebSocket[] = [];

  static reset(): void {
    FakeWebSocket.instances = [];
  }

  static last(): FakeWebSocket {
    const socket = FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
    if (!socket) throw new Error("No WebSocket has been created");
    return socket;
  }

  readonly url: string;
  /** The access cookie the browser would have sent with the upgrade. */
  readonly token: string | null;
  readyState: number = FakeWebSocket.CONNECTING;
  closeCalls = 0;
  /** What the client sent, parsed. */
  readonly sent: unknown[] = [];

  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onerror: ((event: Event) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;

  constructor(url: string) {
    this.url = url;
    this.token = document.cookie.match(/(?:^|; )token=([^;]*)/)?.[1] ?? null;
    FakeWebSocket.instances.push(this);
  }

  serverOpen(): void {
    this.readyState = FakeWebSocket.OPEN;
    this.onopen?.(new Event("open"));
  }

  serverMessage(data: unknown): void {
    this.onmessage?.({ data: JSON.stringify(data) } as MessageEvent);
  }

  serverClose(code: number, reason = ""): void {
    if (this.readyState === FakeWebSocket.CLOSED) return;
    this.readyState = FakeWebSocket.CLOSED;
    this.onclose?.({ code, reason, wasClean: code === 1000 } as CloseEvent);
  }

  send(data: string): void {
    this.sent.push(JSON.parse(data));
  }

  close(code = 1005): void {
    this.closeCalls++;
    if (this.readyState >= FakeWebSocket.CLOSING) return;
    this.readyState = FakeWebSocket.CLOSING;
    void Promise.resolve().then(() => this.serverClose(code));
  }
}

/**
 * An unsigned JWT with the claims `tokenStore.decodeToken` reads. Nothing in
 * the client verifies signatures, so this decodes like a real one.
 */
export function fakeJwt(name: string, expiresInSeconds: number): string {
  const encode = (value: object) =>
    btoa(JSON.stringify(value))
      .replace(/=+$/, "")
      .replace(/\+/g, "-")
      .replace(/\//g, "_");
  const payload = {
    sub: `${name}@example.test`,
    id: name,
    name,
    exp: Math.floor(Date.now() / 1000) + expiresInSeconds,
  };
  return `${encode({ alg: "HS256", typ: "JWT" })}.${encode(payload)}.sig`;
}
