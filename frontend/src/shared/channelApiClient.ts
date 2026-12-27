import type { components, paths } from "../generated/api";
import apiClient from "../utils/apiClientBase";
import { chunked } from "./bulk";
import type { Channel, ChannelMember } from "./types";

/**
 * Lets a failure through. Returning [] here reads as "you are in no channels", so
 * one 502 during a reconnect emptied the list, and `voiceStore`, which leaves a
 * room whose channel has gone, then ended the call. A failed read keeps the
 * list as it was.
 */
export const getUserChannels = async (): Promise<Channel[]> => {
  const response = await apiClient.get<Channel[]>("/channels/me");
  return response.data;
};

type ChannelMembers = components["schemas"]["ChannelMembers"];
type Participants = paths["/channels/bulk/participants"]["post"];
export type ChannelParticipantResponse =
  Participants["responses"][200]["content"]["application/json"];

export const getChannelParticipants = async (
  channelIds: Participants["requestBody"]["content"]["application/json"]
): Promise<ChannelParticipantResponse> => {
  // One request per slice the server accepts (someone with many DMs).
  const pages = await Promise.all(
    chunked(channelIds).map((slice) =>
      apiClient.post<ChannelParticipantResponse>(`/channels/bulk/participants`, slice)
    )
  );
  return Object.assign({}, ...pages.map((response) => response.data));
};

/**
 * The full roster including yourself, unlike `getChannelParticipants`, which
 * leaves the caller out because it exists to title a DM.
 */
export const getChannelMembers = async (
  channelId: string
): Promise<ChannelMember[]> => {
  const response = await apiClient.get<ChannelMembers>(`/channels/${channelId}/members`);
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
  const response = await apiClient.post<Channel>("/channels/group", {
    user_ids: userIds,
    name: name?.trim() || null,
  } satisfies components["schemas"]["GroupDMCreate"]);
  return response.data;
};

export const addGroupDMMember = async (
  channelId: string,
  userId: string
): Promise<ChannelMember[]> => {
  const response = await apiClient.post<ChannelMembers>(`/channels/${channelId}/members`, {
    user_id: userId,
  } satisfies components["schemas"]["GroupDMMemberAdd"]);
  return response.data.members;
};

export const renameGroupDM = async (
  channelId: string,
  name: string
): Promise<Channel> => {
  const response = await apiClient.patch<Channel>(
    `/channels/${channelId}`,
    { name } satisfies components["schemas"]["GroupDMUpdate"]
  );
  return response.data;
};

export const leaveGroupDM = async (channelId: string): Promise<void> => {
  await apiClient.delete(`/channels/${channelId}/members/me`);
};

/** last_message_seq is zero when there is no visible message. */
export type ReadState = components["schemas"]["ReadState"];

/** Unread counts and last activity for every channel you are in. Throws. */
export const getReadStates = async (): Promise<ReadState[]> => {
  const response = await apiClient.get<ReadState[]>("/channels/me/read-states");
  return response.data;
};

/** Read up to message `seq` (the newest shown), or everything there is. */
export const markChannelRead = async (
  channelId: string,
  seq?: number
): Promise<void> => {
  await apiClient.post<components["schemas"]["MarkReadResponse"]>(
    `/channels/${channelId}/read`,
    (seq === undefined ? {} : { seq }) satisfies components["schemas"]["MarkRead"]
  );
};
