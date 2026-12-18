export enum EventType {
  MESSAGE = "message",
  CALL = "call",
  NOTIFICATION = "notification",
  FRIEND_REQUEST = "friend_request",
  // Presence only — someone joined or left a voice channel. The audio itself
  // is between the browser and the SFU and never appears on this socket.
  VOICE_STATE = "voice_state",
  /** A message already in the channel was edited or deleted. */
  MESSAGE_UPDATE = "message_update",
  /**
   * The gateway's first frame, with the state to start from. Not an event: it
   * has no sender or target, and never reaches `eventBus` (`shared/snapshot.ts`).
   */
  READY = "ready",
  /** The gateway's answer to a `resume` (`shared/resume.ts`). Not an event. */
  RESUMED = "resumed",
}

/** Values of `metadata.action`. Mirrors `EventAction` in libs. */
export enum EventAction {
  FRIEND_REQUEST_RECEIVED = "friend_request_received",
  FRIEND_REQUEST_ACCEPTED = "friend_request_accepted",
  /** Friends or requests changed (sent, accepted or declined elsewhere): refetch. */
  FRIENDS_CHANGED = "friends_changed",
  GUILD_INVITE_RECEIVED = "guild_invite_received",
  GUILD_INVITE_REMOVED = "guild_invite_removed",
  CHANNELS_CHANGED = "channels_changed",
  /**
   * A group DM you are already in was renamed or changed roster. Deliberately
   * not a membership change: only that channel's name and member list are
   * stale, so the client refetches those two things and nothing else.
   */
  GROUP_DM_UPDATED = "group_dm_updated",
  /** A guild you stay in changed name, roster or roles. Same reasoning. */
  GUILD_UPDATED = "guild_updated",
  /**
   * Someone you share a channel with changed their avatar. Carries
   * `user_id` and `avatar_url` (null when cleared), applied as-is.
   */
  USER_UPDATED = "user_updated",
  /**
   * You read a channel in another tab or device. Carries `channel_id` and
   * `last_read_seq`, so every tab clears the same unread mark.
   */
  READ_STATE_UPDATED = "read_state_updated",
  /** This socket is sending too fast. `metadata.retry_after` is in seconds. */
  RATE_LIMITED = "rate_limited",
  MESSAGE_EDITED = "message_edited",
  MESSAGE_DELETED = "message_deleted",
  VOICE_JOINED = "voice_joined",
  VOICE_LEFT = "voice_left",
}

/** What kind of thing an event is addressed to. Mirrors `TargetType` in libs. */
export enum TargetType {
  USER = "user",
  CHANNEL = "channel",
}

export type EventPayload = {
  event_id: string;
  event_type: string;
  sender_id: string;
  /**
   * Deprecated. A channel id for `message` and `voice_state`, a user id for
   * `notification` and `friend_request`, with nothing here saying which.
   * `target_type`/`target_id` replace it; the server still sends both.
   * Read through `eventTargetId`, never directly.
   */
  receiver_id: string;
  target_type?: TargetType;
  target_id?: string;
  text: string;
  metadata?: Record<string, unknown>;
  timestamp: string; // ISO 8601 format
};

/**
 * Who or what an event is addressed to: a channel id or a user id, by
 * `target_type`. Reads `target_id` and falls back to the deprecated
 * `receiver_id` only for an event from a server older than the expand phase.
 * Every read goes through here, so the contract phase deletes one line.
 */
export const eventTargetId = (event: EventPayload): string =>
  // `||`, not `??`: an empty string is how proto3 spells "not set"
  event.target_id || event.receiver_id;
