import type { components } from "../generated/api";
import type { AxiosResponse } from "axios";
import apiClient from "../shared/apiClientBase";
import type { Channel } from "../shared/types";
import { type Guild, type GuildMember, type GuildMemberRole } from "./types";

export const getUserGuilds = async (): Promise<Guild[]> => {
  const response = await apiClient.get<Guild[]>("/guilds/me");
  return response.data;
};

export const getGuildMembers = async (
  guildId: string
): Promise<GuildMember[]> => {
  const response = await apiClient.get<GuildMember[]>(`/guilds/${guildId}/members`);
  return response.data;
};

// The validator rejects an explicit null name.
type GuildUpdate = components["schemas"]["GuildUpdate"];

export const patchGuild = async (
  guildId: string,
  update: GuildUpdate & { name?: NonNullable<GuildUpdate["name"]> }
): Promise<Guild> => {
  const response = await apiClient.patch<Guild>(`/guilds/${guildId}`, update);
  return response.data;
};

export const deleteGuild = async (guildId: string): Promise<void> => {
  await apiClient.delete(`/guilds/${guildId}`);
};

export const patchGuildMemberRole = async (
  guildId: string,
  userId: string,
  role: GuildMemberRole
): Promise<GuildMember> => {
  const response = await apiClient.patch<GuildMember>(
    `/guilds/${guildId}/members/${userId}`,
    { role } satisfies components["schemas"]["GuildMemberRoleUpdate"]
  );
  return response.data;
};

export const deleteGuildMember = async (
  guildId: string,
  userId: string
): Promise<void> => {
  await apiClient.delete(`/guilds/${guildId}/members/${userId}`);
};

export type GuildBan = components["schemas"]["GuildBanResponse"];

export const postGuildBan = async (
  guildId: string,
  userId: string
): Promise<void> => {
  await apiClient.post(`/guilds/${guildId}/bans/${userId}`);
};

export const postGuildBanByUsername = async (
  guildId: string,
  username: string
): Promise<void> => {
  await apiClient.post(
    `/guilds/${guildId}/bans`,
    { username } satisfies components["schemas"]["GuildBanCreate"]
  );
};

export const getGuildBans = async (guildId: string): Promise<GuildBan[]> => {
  const response = await apiClient.get<GuildBan[]>(`/guilds/${guildId}/bans`);
  return response.data;
};

export const deleteGuildBan = async (
  guildId: string,
  userId: string
): Promise<void> => {
  await apiClient.delete(`/guilds/${guildId}/bans/${userId}`);
};

/** A username is null for a deleted account, or for an action on nobody. */
export type AuditEntry = components["schemas"]["AuditEntryResponse"];

/** How many the server sends at once: a full page means there may be more. */
export const AUDIT_PAGE = 50;

export const getAuditLog = async (
  guildId: string,
  before?: number
): Promise<AuditEntry[]> => {
  const response = await apiClient.get<AuditEntry[]>(`/guilds/${guildId}/audit-log`, {
    params: { before },
  });
  return response.data;
};

export const deleteLeaveGuild = async (guildId: string): Promise<void> => {
  await apiClient.delete(`/guilds/${guildId}/members/me`);
};

export const postTransferGuild = async (
  guildId: string,
  userId: string
): Promise<Guild> => {
  const response = await apiClient.post<Guild>(`/guilds/${guildId}/transfer`, {
    user_id: userId,
  } satisfies components["schemas"]["GuildTransfer"]);
  return response.data;
};

export type InviteLink = components["schemas"]["InviteLinkResponse"];

export type InviteLinkPreview = components["schemas"]["InviteLinkPreview"];

export const getInviteLinks = async (
  guildId: string
): Promise<InviteLink[]> => {
  const response = await apiClient.get<InviteLink[]>(`/guilds/${guildId}/invite-links`);
  return response.data;
};

export const postInviteLink = async (
  guildId: string,
  options: components["schemas"]["InviteLinkCreate"]
): Promise<InviteLink> => {
  const response = await apiClient.post<InviteLink>(
    `/guilds/${guildId}/invite-links`,
    options
  );
  return response.data;
};

export const deleteInviteLink = async (
  guildId: string,
  code: string
): Promise<void> => {
  await apiClient.delete(`/guilds/${guildId}/invite-links/${code}`);
};

export const getInviteLinkPreview = async (
  code: string
): Promise<InviteLinkPreview> => {
  const response = await apiClient.get<InviteLinkPreview>(`/invites/${encodeURIComponent(code)}`);
  return response.data;
};

export const postAcceptInviteLink = async (
  code: string
): Promise<components["schemas"]["InviteLinkAccepted"]> => {
  const response = await apiClient.post<components["schemas"]["InviteLinkAccepted"]>(
    `/invites/${encodeURIComponent(code)}/accept`
  );
  return response.data;
};

export const deleteGuildChannel = async (channelId: string): Promise<void> => {
  await apiClient.delete(`/channels/${channelId}`);
};

export type GuildChannelCreate = components["schemas"]["GuildChannelCreate"];

export const postCreateGuildChannel = async (
  guildId: string,
  channel: GuildChannelCreate
): Promise<AxiosResponse<Channel>> => {
  return await apiClient.post(`/channels/guild/${guildId}`, channel);
};

/** The inviter is null for old invites, or if that account is gone. */
export type GuildInvite = components["schemas"]["GuildInviteSummary"];

// The server checks exactly one identifier in a model validator.
type Invite = components["schemas"]["GuildMemberInvite"];
type InviteTarget = Invite & (
  | { username: NonNullable<Invite["username"]>; user_id?: null }
  | { user_id: NonNullable<Invite["user_id"]>; username?: null }
);

/** Invite by username (what a person types) or by id (a friend you picked). */
export const postGuildInvite = async (
  guildId: string,
  target: InviteTarget
): Promise<AxiosResponse<components["schemas"]["GuildInviteResponse"]>> => {
  return await apiClient.post(`/guilds/${guildId}/invite`, target);
};

export const getMyGuildInvites = async (): Promise<GuildInvite[]> => {
  const response = await apiClient.get<GuildInvite[]>("/guilds/invites/me");
  return response.data;
};

export const postAcceptGuildInvite = async (
  guildId: string,
  inviteId: string
): Promise<AxiosResponse<GuildMember>> => {
  return await apiClient.post(`/guilds/${guildId}/invites/${inviteId}/accept`);
};

export const deleteGuildInvite = async (
  guildId: string,
  inviteId: string
): Promise<AxiosResponse<void>> => {
  return await apiClient.delete(`/guilds/${guildId}/invites/${inviteId}`);
};

export type GuildCreate = components["schemas"]["GuildCreate"];

export const postCreateGuild = async (
  guild: GuildCreate
): Promise<AxiosResponse<Guild>> => apiClient.post("/guilds/", guild);
