import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { eventBus } from "../realtime/EventBus";
import { EventAction, EventType, type EventPayload } from "../realtime/eventType";
import { useMessageStore } from "./messageStore";
import { forgetUnseen, sendUnseen, sendUntilSeen } from "./unseenMessages";

const emit = (event: Partial<EventPayload>) => eventBus.emit(event as EventPayload);
const framesOf = (socket: WebSocket) =>
  vi.mocked(socket.send).mock.calls.map(([frame]) => frame as string);

function openSocket() {
  return { send: vi.fn() } as unknown as WebSocket;
}

/** A socket whose gateway is ready. */
function connect(keepsIds = true): WebSocket {
  const socket = openSocket();
  sendUnseen(socket, keepsIds);
  return socket;
}

describe("messages sent and not seen to come back", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    forgetUnseen();
    useMessageStore.getState().clearAllMessages();
    vi.useRealTimers();
  });

  it("are sent again after a reconnect, in order", () => {
    const first = connect();
    sendUntilSeen(first, "a", "first");
    sendUntilSeen(first, "b", "second");
    expect(framesOf(first)).toEqual(["first", "second"]);
    expect(framesOf(connect())).toEqual(["first", "second"]);
    // The next socket can drop them too
    expect(framesOf(connect())).toEqual(["first", "second"]);
  });

  it("are not, once the server has delivered them", () => {
    const socket = connect();
    sendUntilSeen(socket, "a", "first");
    sendUntilSeen(socket, "b", "second");
    emit({ event_type: EventType.MESSAGE, event_id: "a", target_id: "c", metadata: { seq: 1, change_seq: 1 } });
    expect(framesOf(connect())).toEqual(["second"]);
  });

  it("are not, once history shows them", () => {
    sendUntilSeen(connect(), "a", "first");
    useMessageStore.setState({ messages: { a: {} as never } });
    expect(framesOf(connect())).toEqual([]);
  });

  it("are not, when that one was refused and given back", () => {
    const socket = connect();
    sendUntilSeen(socket, "a", "refused");
    sendUntilSeen(socket, "b", "second");
    emit({
      event_type: EventType.NOTIFICATION,
      metadata: { action: EventAction.RATE_LIMITED, message_id: "a" },
    });
    expect(framesOf(connect())).toEqual(["second"]);
  });

  it("are not, long after they were written or for the next account", () => {
    sendUntilSeen(connect(), "a", "old");
    vi.advanceTimersByTime(6 * 60 * 1000);
    const socket = connect();
    expect(framesOf(socket)).toEqual([]);
    sendUntilSeen(socket, "b", "theirs");
    forgetUnseen();
    expect(framesOf(connect())).toEqual([]);
  });

  it("go before one written while still being let in", () => {
    sendUntilSeen(connect(), "a", "first");
    const next = openSocket();
    sendUntilSeen(next, "b", "second");
    expect(framesOf(next)).toEqual([]);
    sendUnseen(next, true);
    expect(framesOf(next)).toEqual(["first", "second"]);
  });

  it("are sent once by a gateway that would post them twice", () => {
    sendUntilSeen(connect(), "a", "already sent");
    const old = openSocket();
    sendUntilSeen(old, "b", "waiting");
    sendUnseen(old, false);
    sendUntilSeen(old, "c", "third");
    expect(framesOf(old)).toEqual(["waiting", "third"]);
    expect(framesOf(connect())).toEqual([]);
  });
});
