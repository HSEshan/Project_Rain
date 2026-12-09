/** An uploaded image. `url` is always same-origin `/media/...`. */
export type Attachment = {
  id: string;
  url: string;
  content_type: string;
  width: number;
  height: number;
  size_bytes: number;
};

export type Message = {
  id: string;
  /** Empty when the message is only images. */
  content: string;
  sender_id: string;
  channel_id: string;
  created_at: string;
  /** Position in the channel. History is shown in this order. */
  seq: number;
  /** The number of this message's latest change: `seq` until it is edited.
   * A copy with a lower number than the one held is older, and is ignored. */
  change_seq: number;
  /** Null until someone edits it. */
  edited_at?: string | null;
  /** Set only on a tombstone from the change feed. Never held. */
  deleted_at?: string | null;
  /** In the order they were composed. Absent on messages from older clients. */
  attachments?: Attachment[];
};

export enum ChannelType {
  DM = "dm",
  GROUP_DM = "group_dm",
  GUILD_TEXT = "guild_text",
  GUILD_VOICE = "guild_voice",
}

/** DMs and group DMs: private conversations, listed in the messages sidebar. */
export const DIRECT_CHANNEL_TYPES = [ChannelType.DM, ChannelType.GROUP_DM];

/**
 * Channels you can call in. Mirrors CALLABLE_CHANNEL_TYPES in libs: guild text
 * is the only kind that cannot carry voice.
 */
export const CALLABLE_CHANNEL_TYPES = [
  ChannelType.GUILD_VOICE,
  ChannelType.DM,
  ChannelType.GROUP_DM,
];

export const isDirectChannel = (channel?: Channel) =>
  !!channel && DIRECT_CHANNEL_TYPES.includes(channel.type);

export type Channel = {
  id: string;
  name?: string | null;
  type: ChannelType;
  guild_id?: string | null;
  description?: string | null;
  /** Group DMs only. Moves to the longest-standing member if the owner leaves. */
  owner_id?: string | null;
  created_at: string;
};

export type ChannelMember = {
  user_id: string;
  username: string;
  is_owner: boolean;
};
