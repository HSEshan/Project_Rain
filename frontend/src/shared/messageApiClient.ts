import apiClient from "../utils/apiClientBase";
import type { Message } from "./types";

/** Messages per page of history. The server caps it at 100. */
export const HISTORY_PAGE_SIZE = 50;

export interface MessagePage {
  /** Oldest first. */
  messages: Message[];
  /** Pass back as `before` for the page before this one; null at the start of
   * the channel. Opaque: never parse it. */
  next_cursor: string | null;
}

/**
 * One page of a channel's history: the newest page without `before`, the one
 * before a cursor with it. Throws on failure. An empty page is a statement
 * ("nothing older"), and the view would print it as one.
 */
export const getMessagePage = async (
  channelId: string,
  before?: string
): Promise<MessagePage> => {
  const response = await apiClient.get(`/channels/${channelId}/messages`, {
    params: { limit: HISTORY_PAGE_SIZE, ...(before && { before }) },
  });
  return response.data;
};

export const patchMessage = async (
  messageId: string,
  content: string
): Promise<Message> => {
  const response = await apiClient.patch(`/messages/${messageId}`, { content });
  return response.data;
};

export const deleteMessage = async (messageId: string): Promise<void> => {
  await apiClient.delete(`/messages/${messageId}`);
};
