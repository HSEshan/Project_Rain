import type { components } from "../generated/api";
import apiClient from "../utils/apiClientBase";

export { FriendState } from "../generated/api";

export type MutualGuild = components["schemas"]["MutualGuild"];

/** Mirrors BIO_MAX_LENGTH in `libs.db`, which is where the real cap lives. */
export const BIO_MAX_LENGTH = 190;

/** bio is plain text: never render it as HTML. dm_channel_id is a two-person DM, never a group. */
export type UserProfile = components["schemas"]["UserProfile"];

export const getUserProfile = async (userId: string): Promise<UserProfile> => {
  const response = await apiClient.get<UserProfile>(`/users/${userId}/profile`);
  return response.data;
};

/**
 * Change your own profile. There is no route for changing anyone else's.
 *
 * Sends only the fields being changed, which is what `PATCH` means and what the
 * server reads: omitting `bio` leaves it alone, sending `null` clears it. The
 * updated profile comes back rather than a bare 204, because the person who
 * made the change is the one client rest_api does *not* send an event to.
 */
export const updateMyProfile = async (
  update: components["schemas"]["UserUpdate"]
): Promise<UserProfile> => {
  const response = await apiClient.patch<UserProfile>("/users/me", update);
  return response.data;
};
