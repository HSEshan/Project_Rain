import apiClient from "../utils/apiClientBase";
import type { Message } from "./types";

export const getChannelMessages = async (
  channelId: string
): Promise<Message[]> => {
  // Throws on failure. An empty array here is a statement ("this channel has
  // no messages"), and the view would print it as one.
  const response = await apiClient.get(`/messages/${channelId}`);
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
