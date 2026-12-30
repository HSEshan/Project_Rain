import type { components } from "../generated/api";
import { ChannelType } from "../generated/api";

/** An uploaded image. `url` is always same-origin `/media/...`. */
export type Attachment = components["schemas"]["AttachmentResponse"];

/** Order by seq. Ignore copies with an older change_seq. Only tombstones have deleted_at. */
export type Message = components["schemas"]["MessageResponse"];

export { ChannelType };

/** DMs and group DMs: private conversations, listed in the messages sidebar. */
export const DIRECT_CHANNEL_TYPES = [ChannelType.DM, ChannelType.GROUP_DM];

/** owner_id is for group DMs only, and moves to the longest-standing member if the owner leaves. */
export type Channel = components["schemas"]["ChannelResponse"];

export type ChannelMember = components["schemas"]["ChannelMemberResponse"];
