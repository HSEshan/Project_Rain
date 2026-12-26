import { act, cleanup, render } from "@testing-library/react";
import { StrictMode } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeWebSocket, fakeSession } from "../test/fakeWebSocket";
import { claimTab, type SessionUser } from "../auth/sessionStore";
import { getChanges as realGetChanges } from "../shared/messageApiClient";
import { useMessageStore } from "../shared/messageStore";
import { forgetUnseen, sendUnseen, sendUntilSeen } from "../shared/unseenMessages";
import { useWebSocket, WebSocketProvider } from "./WebsocketProvider";

const getChanges = vi.mocked(realGetChanges);
vi.mock("../shared/messageApiClient", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../shared/messageApiClient")>()),
  getChanges: vi.fn(),
}));

// The session cookie is a real one (`setSession`), and `FakeWebSocket.user`
// records whose it was as each socket opens. `sessionNeedsRefresh` stays real
// too, against the faked clock.
const mocks = vi.hoisted(() => ({
  refreshSession: vi.fn(),
  sessionIsOver: vi.fn(),
  emitResync: vi.fn(),
  emitSessionExpired: vi.fn(),
  restartTab: vi.fn(),
  applySnapshot: vi.fn(),
  snapshotUnavailable: vi.fn(),
}));

vi.mock("../auth/refresh", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../auth/refresh")>()),
  refreshSession: mocks.refreshSession,
  sessionIsOver: mocks.sessionIsOver,
}));

vi.mock("../auth/sessionStore", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../auth/sessionStore")>()),
  restartTab: mocks.restartTab,
}));

vi.mock("../shared/resync", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../shared/resync")>()),
  emitResync: mocks.emitResync,
}));

vi.mock("../shared/snapshot", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../shared/snapshot")>()),
  applySnapshot: mocks.applySnapshot,
  snapshotUnavailable: mocks.snapshotUnavailable,
}));

vi.mock("../shared/session", async (importOriginal) => ({
  ...(await importOriginal<typeof import("../shared/session")>()),
  emitSessionExpired: mocks.emitSessionExpired,
}));

const WS_POLICY_VIOLATION = 1008;
const WS_TRY_AGAIN_LATER = 1013;
const WS_ABNORMAL = 1006;
const WS_INTERNAL_ERROR = 1011;

let ctx: ReturnType<typeof useWebSocket> | null = null;
function Probe() {
  ctx = useWebSocket();
  return null;
}

const tree = () => (
  <WebSocketProvider>
    <Probe />
  </WebSocketProvider>
);

/** The session cookie, as a sign-in or renewal leaves it. */
function setSession(session: SessionUser | null) {
  document.cookie = session
    ? `rain_user=${encodeURIComponent(JSON.stringify(session))}; path=/`
    : "rain_user=; path=/; max-age=0";
}

/** A renewal that succeeds: like the real one, it stores the cookie first. */
const renewTo = (session: SessionUser) => async () => {
  setSession(session);
  return session;
};

function mount() {
  return render(tree());
}

async function advance(ms: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms);
  });
}

/** Let pending promises (a renewal's `.then`) run. */
async function flush() {
  await act(async () => {
    await Promise.resolve();
  });
}

async function fire(fn: () => void) {
  await act(async () => {
    fn();
  });
}

/** Milliseconds until the provider opens its next socket, or null within `limit`. */
async function delayUntilNextSocket(limit = 120_000): Promise<number | null> {
  const before = FakeWebSocket.instances.length;
  let elapsed = 0;
  while (FakeWebSocket.instances.length === before) {
    if (elapsed >= limit) return null;
    await advance(50);
    elapsed += 50;
  }
  return elapsed;
}

/** Open the latest socket and keep it open long enough to count. */
async function establish() {
  const socket = FakeWebSocket.last();
  await fire(() => socket.serverOpen());
  await advance(5000);
  return socket;
}

function deferred<T>() {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((r) => {
    resolve = r;
  });
  return { promise, resolve };
}

let T0: SessionUser;
let T1: SessionUser;

beforeEach(() => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-11-30T12:00:00Z"));
  FakeWebSocket.reset();
  vi.stubGlobal("WebSocket", FakeWebSocket);
  // Jitter at its floor: backoff is exactly half the base delay (500, 1000,
  // 2000 ms ...) and a 1013's floor is exactly its 15 s minimum.
  vi.spyOn(Math, "random").mockReturnValue(0);
  vi.spyOn(console, "log").mockImplementation(() => {});
  vi.spyOn(console, "error").mockImplementation(() => {});

  T0 = fakeSession("first", 3600);
  T1 = fakeSession("renewed", 3600);
  setSession(T0);
  ctx = null;

  mocks.refreshSession.mockReset();
  mocks.sessionIsOver.mockReset().mockReturnValue(false);
  mocks.emitResync.mockReset();
  mocks.emitSessionExpired.mockReset();
  mocks.applySnapshot.mockReset();
  mocks.snapshotUnavailable.mockReset();
});

afterEach(async () => {
  await act(async () => {
    // Unmount under fake timers, so the provider's cleanup clears the timers
    // it actually set.
    cleanup();
  });
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("WebSocketProvider: connecting and backoff", () => {
  it("opens one socket on mount, with no token in its URL", () => {
    mount();
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(FakeWebSocket.last().url).toBe(`ws://${window.location.host}/ws`);
    expect(FakeWebSocket.last().user).toBe(T0.id);
  });

  it("does not resync on the first connection", async () => {
    mount();
    const socket = await establish();
    await fire(() => socket.serverMessage({ event_type: "noop" }));
    expect(mocks.emitResync).not.toHaveBeenCalled();
  });

  it("treats a close within 5 s as a failed attempt: backoff keeps growing, no resync", async () => {
    mount();
    const delays: (number | null)[] = [];
    for (let i = 0; i < 5; i++) {
      const socket = FakeWebSocket.last();
      await fire(() => socket.serverOpen());
      await advance(1000);
      await fire(() => socket.serverClose(WS_INTERNAL_ERROR));
      delays.push(await delayUntilNextSocket());
    }
    expect(delays).toEqual([500, 1000, 2000, 4000, 8000]);
    expect(mocks.emitResync).not.toHaveBeenCalled();
  });

  it("caps the delay at 30 s and keeps retrying", async () => {
    mount();
    let delay: number | null = null;
    for (let i = 0; i < 9; i++) {
      // Refused before it ever opened.
      await fire(() => FakeWebSocket.last().serverClose(WS_ABNORMAL));
      delay = await delayUntilNextSocket();
    }
    // Full jitter at its floor: half of the 30 s cap.
    expect(delay).toBe(15000);
  });

  it("a socket open for 5 s is established: resyncs after a prior close and resets backoff", async () => {
    mount();
    for (let i = 0; i < 2; i++) {
      const socket = FakeWebSocket.last();
      await fire(() => socket.serverOpen());
      await fire(() => socket.serverClose(WS_ABNORMAL));
      await delayUntilNextSocket();
    }

    const socket = FakeWebSocket.last();
    await fire(() => socket.serverOpen());
    await advance(4999);
    expect(mocks.emitResync).not.toHaveBeenCalled();
    await advance(1);
    expect(mocks.emitResync).toHaveBeenCalledTimes(1);

    await fire(() => socket.serverClose(WS_ABNORMAL));
    expect(await delayUntilNextSocket()).toBe(500);

    // The close after an established connection needs a resync too.
    await establish();
    expect(mocks.emitResync).toHaveBeenCalledTimes(2);
  });

  it("a server frame establishes the socket at once", async () => {
    mount();
    const first = FakeWebSocket.last();
    await fire(() => first.serverOpen());
    await fire(() => first.serverClose(WS_ABNORMAL));
    await delayUntilNextSocket();
    await fire(() => FakeWebSocket.last().serverClose(WS_ABNORMAL));
    expect(await delayUntilNextSocket()).toBe(1000);

    const socket = FakeWebSocket.last();
    await fire(() => socket.serverOpen());
    await fire(() => socket.serverMessage({ event_type: "noop" }));
    expect(mocks.emitResync).toHaveBeenCalledTimes(1);

    await fire(() => socket.serverClose(WS_ABNORMAL));
    expect(await delayUntilNextSocket()).toBe(500);
  });

  it("waits at least 15 s after a 1013", async () => {
    mount();
    const socket = FakeWebSocket.last();
    await fire(() => socket.serverOpen());
    await fire(() => socket.serverClose(WS_TRY_AGAIN_LATER));
    const delay = await delayUntilNextSocket();
    expect(delay).not.toBeNull();
    expect(delay!).toBeGreaterThanOrEqual(15000);
  });

  it("jitters a 1013 up to twice the minimum", async () => {
    vi.mocked(Math.random).mockReturnValue(0.999);
    mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_TRY_AGAIN_LATER));
    const delay = await delayUntilNextSocket();
    expect(delay!).toBeGreaterThanOrEqual(29950);
    expect(delay!).toBeLessThanOrEqual(30000);
  });
});

describe("WebSocketProvider: a refused token (1008)", () => {
  it("forces one renewal and reconnects at once with the renewed token", async () => {
    mocks.refreshSession.mockImplementation(renewTo(T1));
    mount();
    const first = await establish();

    await fire(() => first.serverClose(WS_POLICY_VIOLATION));
    await flush();

    expect(mocks.refreshSession).toHaveBeenCalledTimes(1);
    expect(mocks.refreshSession).toHaveBeenCalledWith({ force: true });
    expect(FakeWebSocket.instances).toHaveLength(2);
    expect(FakeWebSocket.last().user).toBe(T1.id);
  });

  it("renews only once per outage: a second 1008 backs off instead", async () => {
    mocks.refreshSession.mockImplementation(renewTo(T1));
    mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_POLICY_VIOLATION));
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(2);

    // The renewed token is refused as well.
    await fire(() => FakeWebSocket.last().serverClose(WS_POLICY_VIOLATION));
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(2);
    expect(await delayUntilNextSocket()).toBe(500);
    await fire(() => FakeWebSocket.last().serverClose(WS_POLICY_VIOLATION));
    expect(await delayUntilNextSocket()).toBe(1000);

    expect(mocks.refreshSession).toHaveBeenCalledTimes(1);
  });

  it("re-arms the renewal once a connection establishes", async () => {
    mocks.refreshSession.mockImplementation(renewTo(T1));
    mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_POLICY_VIOLATION));
    await flush();
    const renewed = await establish();

    await fire(() => renewed.serverClose(WS_POLICY_VIOLATION));
    await flush();
    expect(mocks.refreshSession).toHaveBeenCalledTimes(2);
  });

  it("ends the session when the renewal is refused, and stops reconnecting", async () => {
    mocks.refreshSession.mockResolvedValue(null);
    mocks.sessionIsOver.mockReturnValue(true);
    mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_POLICY_VIOLATION));
    await flush();

    expect(mocks.emitSessionExpired).toHaveBeenCalledTimes(1);
    expect(await delayUntilNextSocket()).toBeNull();
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it("backs off when the renewal fails for an outage, and may renew again", async () => {
    mocks.refreshSession.mockResolvedValue(null);
    mocks.sessionIsOver.mockReturnValue(false);
    mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_POLICY_VIOLATION));
    await flush();
    expect(mocks.emitSessionExpired).not.toHaveBeenCalled();
    expect(await delayUntilNextSocket()).toBe(500);

    await fire(() => FakeWebSocket.last().serverClose(WS_POLICY_VIOLATION));
    await flush();
    expect(mocks.refreshSession).toHaveBeenCalledTimes(2);
  });

  // The 1008 branch used to set `shouldReconnectRef` back to true when the
  // renewal settled, without asking whether `disconnect()` or an unmount had
  // cleared it meanwhile, so a socket was opened for a provider told to stop.
  it("does not reconnect when disconnect() is called during the renewal", async () => {
    const renewal = deferred<SessionUser | null>();
    mocks.refreshSession.mockReturnValue(renewal.promise);
    mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_POLICY_VIOLATION));
    await fire(() => ctx!.disconnect());

    setSession(T1);
    renewal.resolve(T1);
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(await delayUntilNextSocket()).toBeNull();
  });

  it("does not reconnect when unmounted during the renewal", async () => {
    const renewal = deferred<SessionUser | null>();
    mocks.refreshSession.mockReturnValue(renewal.promise);
    const view = mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_POLICY_VIOLATION));
    view.unmount();

    setSession(T1);
    renewal.resolve(T1);
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(await delayUntilNextSocket()).toBeNull();
  });

  it("disconnect() then reconnect() during the renewal opens exactly one socket", async () => {
    const renewal = deferred<SessionUser | null>();
    mocks.refreshSession.mockReturnValue(renewal.promise);
    mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_POLICY_VIOLATION));
    await fire(() => ctx!.disconnect());
    await fire(() => ctx!.reconnect());
    expect(FakeWebSocket.instances).toHaveLength(2);

    setSession(T1);
    renewal.resolve(T1);
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(2);
    expect(ctx!.getWs()).toBe(FakeWebSocket.last());
  });
});

describe("WebSocketProvider: which token a reconnect uses", () => {
  // Review R2-H1: reconnects once used the page-load token forever.
  it("reconnects after a non-1008 close with the current token", async () => {
    const view = mount();
    const first = await establish();

    // `SessionWatch` renews in the background: the cookie moves on and the
    // tree re-renders.
    setSession(T1);
    view.rerender(tree());

    await fire(() => first.serverClose(WS_ABNORMAL));
    await delayUntilNextSocket();
    expect(FakeWebSocket.last().user).toBe(T1.id);
  });

  it("renews first when the page-load token has expired by the time it reconnects", async () => {
    T0 = fakeSession("first", 600);
    setSession(T0);
    mocks.refreshSession.mockImplementation(renewTo(T1));
    mount();
    const first = await establish();

    // Ten minutes later the token is past its `exp`, and nothing renewed it.
    await advance(600_000);
    await fire(() => first.serverClose(WS_ABNORMAL));
    await delayUntilNextSocket();

    expect(mocks.refreshSession).toHaveBeenCalledTimes(1);
    expect(mocks.refreshSession).toHaveBeenCalledWith();
    expect(FakeWebSocket.last().user).toBe(T1.id);
  });
});

describe("WebSocketProvider: renewing a stale token before connecting", () => {
  it.each([
    ["an expired", -60],
    ["a nearly expired (inside the 120 s window)", 60],
  ])("%s token is renewed, unforced, before any socket opens", async (_, expiresIn) => {
    setSession(fakeSession("stale", expiresIn));
    const renewal = deferred<SessionUser | null>();
    mocks.refreshSession.mockReturnValue(renewal.promise);
    mount();

    expect(mocks.refreshSession).toHaveBeenCalledTimes(1);
    expect(mocks.refreshSession).toHaveBeenCalledWith();
    expect(FakeWebSocket.instances).toHaveLength(0);

    setSession(T1);
    renewal.resolve(T1);
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(FakeWebSocket.last().user).toBe(T1.id);
  });

  it("a missing cookie is renewed too", async () => {
    setSession(null);
    mocks.refreshSession.mockImplementation(renewTo(T1));
    mount();
    await flush();
    expect(FakeWebSocket.last().user).toBe(T1.id);
  });

  it("a fresh token connects without asking", () => {
    mount();
    expect(mocks.refreshSession).not.toHaveBeenCalled();
    expect(FakeWebSocket.last().user).toBe(T0.id);
  });

  it("a refused renewal ends the session and never opens a socket", async () => {
    setSession(fakeSession("stale", -60));
    mocks.refreshSession.mockResolvedValue(null);
    mocks.sessionIsOver.mockReturnValue(true);
    mount();
    await flush();

    expect(mocks.emitSessionExpired).toHaveBeenCalledTimes(1);
    expect(await delayUntilNextSocket()).toBeNull();
    expect(FakeWebSocket.instances).toHaveLength(0);
    expect(mocks.refreshSession).toHaveBeenCalledTimes(1);
  });

  it("a renewal lost to an outage backs off and tries the renewal again", async () => {
    setSession(fakeSession("stale", -60));
    mocks.refreshSession.mockResolvedValueOnce(null).mockImplementationOnce(renewTo(T1));
    mocks.sessionIsOver.mockReturnValue(false);
    mount();
    await flush();
    expect(mocks.emitSessionExpired).not.toHaveBeenCalled();
    expect(FakeWebSocket.instances).toHaveLength(0);

    await advance(500);
    await flush();
    expect(mocks.refreshSession).toHaveBeenCalledTimes(2);
    expect(FakeWebSocket.last().user).toBe(T1.id);
  });

  it("connects once after a renewal even if the new token looks stale here", async () => {
    // A browser clock that runs fast: renewing again would never end
    setSession(fakeSession("stale", -60));
    mocks.refreshSession.mockImplementation(renewTo(fakeSession("renewed", 30)));
    mount();
    await flush();
    expect(mocks.refreshSession).toHaveBeenCalledTimes(1);
    expect(FakeWebSocket.instances).toHaveLength(1);
  });

  it("a renewal that rejects does not wedge future connects", async () => {
    setSession(fakeSession("stale", -60));
    mocks.refreshSession
      .mockRejectedValueOnce(new Error("boom"))
      .mockImplementationOnce(renewTo(T1));
    mount();
    await flush();
    await advance(500);
    await flush();
    expect(FakeWebSocket.last().user).toBe(T1.id);
  });

  it("disconnect() during the renewal stops: no socket when it lands", async () => {
    setSession(fakeSession("stale", -60));
    const renewal = deferred<SessionUser | null>();
    mocks.refreshSession.mockReturnValue(renewal.promise);
    mount();
    await fire(() => ctx!.disconnect());

    setSession(T1);
    renewal.resolve(T1);
    await flush();
    expect(await delayUntilNextSocket()).toBeNull();
    expect(FakeWebSocket.instances).toHaveLength(0);
  });

  it("unmount during the renewal stops: no socket when it lands", async () => {
    setSession(fakeSession("stale", -60));
    const renewal = deferred<SessionUser | null>();
    mocks.refreshSession.mockReturnValue(renewal.promise);
    const view = mount();
    view.unmount();

    setSession(T1);
    renewal.resolve(T1);
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(0);
  });

  it("a connect during the renewal starts no second renewal or socket", async () => {
    setSession(fakeSession("stale", -60));
    const renewal = deferred<SessionUser | null>();
    mocks.refreshSession.mockReturnValue(renewal.promise);
    mount();

    await fire(() => ctx!.reconnect());
    await fire(() => ctx!.reconnect());
    expect(mocks.refreshSession).toHaveBeenCalledTimes(1);

    setSession(T1);
    renewal.resolve(T1);
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(await delayUntilNextSocket(10_000)).toBeNull();
  });

  it("survives StrictMode's double mount during the renewal", async () => {
    setSession(fakeSession("stale", -60));
    const renewal = deferred<SessionUser | null>();
    mocks.refreshSession.mockReturnValue(renewal.promise);
    render(<StrictMode>{tree()}</StrictMode>);
    expect(mocks.refreshSession).toHaveBeenCalledTimes(1);

    setSession(T1);
    renewal.resolve(T1);
    await flush();
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(FakeWebSocket.last().user).toBe(T1.id);
  });
});

describe("WebSocketProvider: disconnect and unmount", () => {
  it("disconnect() closes the socket and stops reconnecting", async () => {
    mount();
    const socket = await establish();
    await fire(() => ctx!.disconnect());
    await flush();

    expect(socket.closeCalls).toBe(1);
    expect(ctx!.isConnected).toBe(false);
    expect(await delayUntilNextSocket()).toBeNull();
  });

  it("reconnect() after disconnect() opens a new socket", async () => {
    mount();
    await establish();
    await fire(() => ctx!.disconnect());
    await flush();
    await fire(() => ctx!.reconnect());
    expect(FakeWebSocket.instances).toHaveLength(2);
  });

  it("disconnect() then reconnect() before the old close lands leaves exactly one live socket", async () => {
    mount();
    const old = await establish();
    // Both before the old socket's close event, which arrives on a microtask.
    await fire(() => {
      ctx!.disconnect();
      ctx!.reconnect();
    });
    await flush();
    expect(old.readyState).toBe(FakeWebSocket.CLOSED);
    expect(FakeWebSocket.instances).toHaveLength(2);
    const replacement = FakeWebSocket.last();
    expect(ctx!.getWs()).toBe(replacement);

    // The stale close neither orphaned the replacement nor queued a third.
    expect(await delayUntilNextSocket()).toBeNull();
    await fire(() => replacement.serverOpen());
    expect(ctx!.isConnected).toBe(true);
    await advance(5000);
    // The replacement's establish timer survived, and the gap left by the
    // disconnect is resynced.
    expect(mocks.emitResync).toHaveBeenCalledTimes(1);
    expect(ctx!.getWs()).toBe(replacement);
  });

  it("unmount clears the establish timer and detaches the socket", async () => {
    const view = mount();
    const socket = FakeWebSocket.last();
    await fire(() => socket.serverOpen());
    expect(vi.getTimerCount()).toBe(1);

    view.unmount();
    expect(vi.getTimerCount()).toBe(0);
    expect(socket.closeCalls).toBe(1);
    expect(socket.onclose).toBeNull();
    await flush();
    expect(await delayUntilNextSocket()).toBeNull();
    expect(mocks.emitResync).not.toHaveBeenCalled();
  });

  it("unmount clears a pending reconnect", async () => {
    const view = mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_ABNORMAL));
    expect(vi.getTimerCount()).toBe(1);

    view.unmount();
    expect(vi.getTimerCount()).toBe(0);
    expect(await delayUntilNextSocket()).toBeNull();
  });
});

describe("WebSocketProvider: the READY frame", () => {
  const ready = (snapshot: object | null) => ({ event_type: "ready", snapshot });

  it("applies the snapshot before a reconnect resyncs, and says so", async () => {
    mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_ABNORMAL));
    await delayUntilNextSocket();
    const socket = FakeWebSocket.last();
    await fire(() => socket.serverOpen());
    mocks.emitResync.mockImplementation(() =>
      expect(mocks.applySnapshot).toHaveBeenCalledTimes(1)
    );
    await fire(() => socket.serverMessage(ready({ channels: [] })));

    expect(mocks.applySnapshot).toHaveBeenCalledWith({ channels: [] });
    expect(mocks.emitResync).toHaveBeenCalledExactlyOnceWith(true);
  });

  it("resyncs in full when the gateway had no snapshot", async () => {
    mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_ABNORMAL));
    await delayUntilNextSocket();
    mocks.snapshotUnavailable.mockReset();
    await fire(() => FakeWebSocket.last().serverOpen());
    await fire(() => FakeWebSocket.last().serverMessage(ready(null)));

    expect(mocks.applySnapshot).not.toHaveBeenCalled();
    expect(mocks.snapshotUnavailable).toHaveBeenCalledTimes(1);
    expect(mocks.emitResync).toHaveBeenCalledExactlyOnceWith(false);
  });

  it("says there is no snapshot when the socket is refused", async () => {
    mount();
    await fire(() => FakeWebSocket.last().serverClose(WS_TRY_AGAIN_LATER));
    expect(mocks.snapshotUnavailable).toHaveBeenCalledTimes(1);
  });

  // Signing out disconnects; the next account must not get this one's state
  it("ignores a snapshot from a socket it has let go of", async () => {
    mount();
    const old = FakeWebSocket.last();
    await fire(() => old.serverOpen());
    await fire(() => {
      ctx!.disconnect();
      old.serverMessage(ready({ channels: [] }));
    });
    expect(mocks.applySnapshot).not.toHaveBeenCalled();
  });
});

describe("WebSocketProvider: resuming", () => {
  const feed = { changes: [], cursor: 9, has_more: false, reload: false };

  beforeEach(() => {
    useMessageStore.setState({ cursor: { c1: 7 }, status: { c1: "ready" } });
    getChanges.mockReset().mockResolvedValue(feed);
  });
  afterEach(() => useMessageStore.getState().clearAllMessages());

  /** Drop the first connection and bring up a second, with READY. */
  async function comeBack() {
    mount();
    await fire(() => FakeWebSocket.last().serverOpen());
    await fire(() => FakeWebSocket.last().serverClose(WS_ABNORMAL));
    await delayUntilNextSocket();
    const socket = FakeWebSocket.last();
    await fire(() => socket.serverOpen());
    await fire(() =>
      socket.serverMessage({ event_type: "ready", snapshot: { channels: [] }, keeps_ids: true })
    );
    return socket;
  }
  const cursor = () => useMessageStore.getState().cursor.c1;

  it("sends its cursors on the first connection, without a resync", async () => {
    mount();
    const socket = FakeWebSocket.last();
    await fire(() => socket.serverOpen());
    await fire(() => socket.serverMessage({ event_type: "ready", snapshot: null }));
    expect(socket.sent).toEqual([{ event_type: "resume", cursors: { c1: 7 } }]);
    expect(mocks.emitResync).not.toHaveBeenCalled();
  });

  it("sends its cursors on a reconnect, and applies the answer", async () => {
    const socket = await comeBack();
    expect(socket.sent).toEqual([{ event_type: "resume", cursors: { c1: 7 } }]);
    await fire(() =>
      socket.serverMessage({ event_type: "resumed", channels: { c1: feed } })
    );
    await advance(5000);
    expect(cursor()).toBe(9);
    expect(getChanges).not.toHaveBeenCalled();
  });

  it("sends a message again that the last socket swallowed", async () => {
    const swallows = { send: vi.fn() } as unknown as WebSocket;
    sendUnseen(swallows, true);
    sendUntilSeen(swallows, "m1", '{"id":"m1"}');
    const socket = await comeBack();
    expect(socket.sent).toContainEqual({ id: "m1" });
    forgetUnseen();
  });

  it("opens no socket as the account another tab signed in to", async () => {
    mount();
    await fire(() => FakeWebSocket.last().serverOpen());
    claimTab(T0.id);
    setSession(fakeSession("someone-else", 3600));
    await fire(() => FakeWebSocket.last().serverClose(WS_ABNORMAL));
    await advance(60_000);
    claimTab(null);
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(mocks.restartTab).toHaveBeenCalled();
  });

  it("asks rest_api when the gateway does not answer", async () => {
    await comeBack();
    await advance(2999);
    expect(getChanges).not.toHaveBeenCalled();
    await advance(1);
    expect(getChanges).toHaveBeenCalledExactlyOnceWith("c1", 7);
    expect(cursor()).toBe(9);
  });

  it("does not wait for an answer from a socket that closed", async () => {
    const socket = await comeBack();
    await fire(() => socket.serverClose(WS_ABNORMAL));
    expect(getChanges).toHaveBeenCalledTimes(1);
  });
});
