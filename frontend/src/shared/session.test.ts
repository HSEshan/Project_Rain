import { beforeEach, describe, expect, it, vi } from "vitest";

// The module keeps its latch and handlers at module scope, so every test gets
// a fresh copy.
async function load() {
  vi.resetModules();
  return import("./session");
}

beforeEach(() => {
  sessionStorage.clear();
});

const me = { id: "me", username: "me", exp: 1 };

describe("session expiry", () => {
  it("tells the handler once per expiry, however many requests fail", async () => {
    const session = await load();
    const handler = vi.fn();
    session.onSessionExpired(handler);

    session.emitSessionExpired();
    session.emitSessionExpired();
    session.emitSessionExpired();
    expect(handler).toHaveBeenCalledTimes(1);
  });

  it("hears the next expiry after a sign-in resets the latch", async () => {
    const session = await load();
    const handler = vi.fn();
    session.onSessionExpired(handler);

    session.emitSessionExpired();
    session.resetSessionExpiry();
    session.emitSessionExpired();
    expect(handler).toHaveBeenCalledTimes(2);
  });

  it("a successful renewal reopens the latch and reports the new session", async () => {
    const session = await load();
    const expired = vi.fn();
    const refreshed = vi.fn();
    session.onSessionExpired(expired);
    session.onSessionRenewed(refreshed);

    session.emitSessionExpired();
    session.emitSessionRenewed(me);
    session.emitSessionExpired();

    expect(refreshed).toHaveBeenCalledWith(me);
    expect(expired).toHaveBeenCalledTimes(2);
  });

  it("an unsubscribe only removes its own handler", async () => {
    const session = await load();
    const first = vi.fn();
    const second = vi.fn();
    const unsubscribeFirst = session.onSessionExpired(first);
    session.onSessionExpired(second);

    // A stale cleanup (StrictMode's first mount) must not drop the live one.
    unsubscribeFirst();
    session.emitSessionExpired();
    expect(first).not.toHaveBeenCalled();
    expect(second).toHaveBeenCalledTimes(1);
  });

  it("does not throw with no handler registered", async () => {
    const session = await load();
    expect(() => session.emitSessionExpired()).not.toThrow();
    expect(() => session.emitSessionRenewed(me)).not.toThrow();
  });
});

describe("the expired flag for the login screen", () => {
  it("is read once and then cleared", async () => {
    const session = await load();
    expect(session.consumeSessionExpired()).toBe(false);

    session.markSessionExpired();
    expect(session.consumeSessionExpired()).toBe(true);
    expect(session.consumeSessionExpired()).toBe(false);
  });

  it("survives storage that throws", async () => {
    const session = await load();
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => {
      throw new Error("QuotaExceededError");
    });
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => {
      throw new Error("SecurityError");
    });
    expect(() => session.markSessionExpired()).not.toThrow();
    expect(session.consumeSessionExpired()).toBe(false);
  });
});
