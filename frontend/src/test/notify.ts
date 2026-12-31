import { eventBus } from "../realtime/EventBus";
import { EventType, TargetType } from "../realtime/eventType";

export function notify(metadata: Record<string, unknown>) {
  eventBus.emit({
    event_id: "event",
    event_type: EventType.NOTIFICATION,
    sender_id: "other",
    target_type: TargetType.USER,
    target_id: "me",
    text: "",
    timestamp: "2026-01-01T00:00:00Z",
    metadata,
  });
}
