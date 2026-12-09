import apiClient from "../utils/apiClientBase";
import type { Message } from "./types";

/** Messages per page of history. The server caps it at 100. */
export const HISTORY_PAGE_SIZE = 50;
/** Changes per catch-up request. More than this and the client starts the
 * channel over from its newest page instead: after that much, a page is less
 * to download than the changes, and the reader is at the bottom anyway. */
export const CHANGES_PAGE_SIZE = 200;

export interface MessagePage {
  /** Oldest first. */
  messages: Message[];
  /** Pass back as `before` for the page before this one; null at the start of
   * the channel. Opaque: never parse it. */
  next_cursor: string | null;
  /** The channel's newest change number when the page was read. Every change
   * up to it is reflected in `messages`. */
  head: number;
}

export interface ChangeFeed {
  /** Each message changed after `after`, as it is now, in change order.
   * Deleted ones are tombstones: `deleted_at` set, no text. */
  changes: Message[];
  /** Pass back as `after`. May be past the last change listed. */
  cursor: number;
  has_more: boolean;
  /** This channel cannot be caught up from `after`: load it again. */
  reload: boolean;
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

/** Every message created, edited or deleted after change number `after`. */
export const getChanges = async (
  channelId: string,
  after: number
): Promise<ChangeFeed> => {
  const response = await apiClient.get(`/channels/${channelId}/changes`, {
    params: { after, limit: CHANGES_PAGE_SIZE },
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
