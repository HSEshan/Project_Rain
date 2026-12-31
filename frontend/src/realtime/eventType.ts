import type { components } from "../generated/api";

export { EventAction, EventType, TargetType } from "../generated/api";

export type EventPayload = components["schemas"]["Event"];

// Gateway frames never reach the event bus.
export enum FrameType {
  READY = "ready",
  RESUMED = "resumed",
}
