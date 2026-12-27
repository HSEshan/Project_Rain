import type { components } from "../generated/api";
import apiClient from "../utils/apiClientBase";
import type { Message } from "./types";

/** Messages per page of history. The server caps it at 100. */
export const HISTORY_PAGE_SIZE = 50;
/** Changes per catch-up request. More than this and the client starts the
 * channel over from its newest page instead: after that much, a page is less
 * to download than the changes, and the reader is at the bottom anyway. */
export const CHANGES_PAGE_SIZE = 200;

/** Oldest first. Pass the opaque next_cursor as before. Null means the start. */
export type MessagePage = components["schemas"]["MessagePage"];

/** Pass cursor as after, even if it is past the last change listed. */
export type ChangeFeed = components["schemas"]["ChangeFeed"];

/**
 * One page of a channel's history: the newest page without `before`, the one
 * before a cursor with it. Throws on failure. An empty page is a statement
 * ("nothing older"), and the view would print it as one.
 */
export const getMessagePage = async (
  channelId: string,
  before?: string
): Promise<MessagePage> => {
  const response = await apiClient.get<MessagePage>(`/channels/${channelId}/messages`, {
    params: { limit: HISTORY_PAGE_SIZE, ...(before && { before }) },
  });
  return response.data;
};

/** Every message created, edited or deleted after change number `after`. */
export const getChanges = async (
  channelId: string,
  after: number
): Promise<ChangeFeed> => {
  const response = await apiClient.get<ChangeFeed>(`/channels/${channelId}/changes`, {
    params: { after, limit: CHANGES_PAGE_SIZE },
  });
  return response.data;
};

export const patchMessage = async (
  messageId: string,
  content: string
): Promise<Message> => {
  const response = await apiClient.patch<Message>(
    `/messages/${messageId}`,
    { content } satisfies components["schemas"]["MessageEdit"]
  );
  return response.data;
};

export const deleteMessage = async (messageId: string): Promise<void> => {
  await apiClient.delete(`/messages/${messageId}`);
};
