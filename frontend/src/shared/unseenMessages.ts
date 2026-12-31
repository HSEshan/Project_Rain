import { eventBus } from "../realtime/EventBus";
import { EventAction, EventType, type EventPayload } from "../realtime/eventType";
import { useMessageStore } from "./messageStore";

/**
 * Messages sent and not yet seen to come back. A socket accepts a frame even
 * while the other end is closing, and that frame is gone, so each is kept until
 * the server delivers it to us like to everyone else, and sent again after a
 * reconnect. The id is ours, and the server ignores one it already has
 * (`backend/ws_gateway/src/message/dispatcher.py`), so this never posts twice.
 */
const unseen = new Map<string, { frame: string; writtenAt: number; sent: boolean }>();

/** The socket whose gateway has answered, and whether it keeps our ids. One from
 * before they existed (mid-deploy) would post a message sent again twice. */
let ready: { socket: WebSocket; keepsIds: boolean } | null = null;

/** A message turning up much later than it was written surprises everyone. */
const KEEP_MS = 5 * 60 * 1000;

/** On a socket still being let in, it waits, or it would overtake older ones. */
export function sendUntilSeen(socket: WebSocket, id: string, frame: string): void {
  const sent = ready?.socket === socket;
  if (sent) socket.send(frame);
  if (!sent || ready?.keepsIds) unseen.set(id, { frame, writtenAt: Date.now(), sent });
}

/** Once per socket, when its gateway is ready. In the order they were written. */
export function sendUnseen(socket: WebSocket, keepsIds: boolean): void {
  ready = { socket, keepsIds };
  const { messages } = useMessageStore.getState();
  for (const [id, message] of unseen) {
    const wanted =
      !messages[id] &&
      Date.now() - message.writtenAt <= KEEP_MS &&
      (keepsIds || !message.sent);
    if (wanted) {
      socket.send(message.frame);
      message.sent = true;
    }
    if (!wanted || !keepsIds) unseen.delete(id);
  }
}

/** Signed out: what is left was written by someone else. */
export function forgetUnseen(): void {
  unseen.clear();
  ready = null;
}

eventBus.on(EventType.MESSAGE, (event: EventPayload) => {
  unseen.delete(event.event_id);
});

// Refused for sending too fast. The composer gives it back, to be sent again by
// hand under a new id.
eventBus.on(EventType.NOTIFICATION, (event: EventPayload) => {
  if (event.metadata?.action !== EventAction.RATE_LIMITED) return;
  unseen.delete(String(event.metadata.message_id));
});
