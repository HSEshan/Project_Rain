import apiClient from "../utils/apiClientBase";
import { chunked } from "./bulk";
import type { Channel, ChannelMember } from "./types";

/**
 * Lets a failure through. Returning [] here reads as "you are in no channels", so
 * one 502 during a reconnect emptied the list, and `voiceStore`, which leaves a
 * room whose channel has gone, then ended the call. `fetchUserChannels` catches
 * this and keeps what it has.
 */
export const getUserChannels = async (): Promise<Channel[]> => {
  const response = await apiClient.get("/channels/me");
  return response.data;
};

export type ChannelParticipantResponse = Record<string, string[]>;

export const getChannelParticipants = async (
  channelIds: string[]
): Promise<ChannelParticipantResponse> => {
  try {
    // One request per slice the server accepts (someone with many DMs).
    const pages = await Promise.all(
      chunked(channelIds).map((slice) =>
        apiClient.post(`/channels/bulk/participants`, slice)
      )
    );
    return Object.assign({}, ...pages.map((response) => response.data));
  } catch (error) {
    console.error(" Failed to fetch channel participants", error);
    return {};
  }
};

/** One channel's current metadata. Used after a group DM is renamed. */
export const getChannel = async (channelId: string): Promise<Channel | null> => {
  try {
    const response = await apiClient.get(`/channels/${channelId}`);
    return response.data;
  } catch (error) {
    console.error(" Failed to fetch channel", error);
    return null;
  }
};

/**
 * The full roster including yourself, unlike `getChannelParticipants`, which
 * leaves the caller out because it exists to title a DM.
 */
export const getChannelMembers = async (
  channelId: string
): Promise<ChannelMember[]> => {
  const response = await apiClient.get(`/channels/${channelId}/members`);
  return response.data.members;
};

/**
 * These four throw rather than swallowing. They are mutations the user is
 * watching happen, and a silent failure leaves the UI asserting something that
 * did not happen. The read helpers above are the opposite case: a failed
 * refresh should leave the last known state on screen.
 */
export const createGroupDM = async (
  userIds: string[],
  name?: string
): Promise<Channel> => {
  const response = await apiClient.post("/channels/group", {
    user_ids: userIds,
    name: name?.trim() || null,
  });
  return response.data;
};

export const addGroupDMMember = async (
  channelId: string,
  userId: string
): Promise<ChannelMember[]> => {
  const response = await apiClient.post(`/channels/${channelId}/members`, {
    user_id: userId,
  });
  return response.data.members;
};

export const renameGroupDM = async (
  channelId: string,
  name: string
): Promise<Channel> => {
  const response = await apiClient.patch(`/channels/${channelId}`, { name });
  return response.data;
};

export const leaveGroupDM = async (channelId: string): Promise<void> => {
  await apiClient.delete(`/channels/${channelId}/members/me`);
};

export interface ReadState {
  channel_id: string;
  /** Every message numbered at or below this has been read. */
  last_read_seq: number;
  /** The newest visible message's number, 0 when there is none. */
  last_message_seq: number;
  last_message_at: string | null;
  unread_count: number;
}

/** Unread counts and last activity for every channel you are in. Throws. */
export const getReadStates = async (): Promise<ReadState[]> => {
  const response = await apiClient.get("/channels/me/read-states");
  return response.data;
};

/** Read up to message `seq` (the newest shown), or everything there is. */
export const markChannelRead = async (
  channelId: string,
  seq?: number
): Promise<void> => {
  await apiClient.post(
    `/channels/${channelId}/read`,
    seq === undefined ? {} : { seq }
  );
};
