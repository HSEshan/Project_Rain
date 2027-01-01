import { useQuery, type QueryKey } from "@tanstack/react-query";
import {
  deleteGuildInvite,
  getGuildMembers,
  getMyGuildInvites,
  getUserGuilds,
  postAcceptGuildInvite,
  type GuildInvite,
} from "./apiClient";
import type { Guild, GuildMember } from "./types";
import { queryClient, readAgain, setFromSnapshot } from "../shared/queryClient";
import { onResync } from "../shared/resync";
import { fromSnapshot, onSnapshot } from "../shared/snapshot";
import { eventBus } from "../realtime/EventBus";
import { EventAction, EventType, type EventPayload } from "../realtime/eventType";

export const guildKeys = {
  all: ["guilds"],
  list: ["guilds", "list"],
  invites: ["guilds", "invites"],
  everyMembers: ["guilds", "members"],
  members: (guildId: string | undefined) => ["guilds", "members", guildId],
};

const readGuilds = fromSnapshot((lists) => lists.guilds, () => getUserGuilds());

/**
 * Until `data` is there, "not in this guild" means "not known yet".
 * Ask `data`, not `isSuccess`: a failed refresh clears that and keeps the list.
 */
export const useGuilds = () =>
  useQuery({ queryKey: guildKeys.list, queryFn: readGuilds });

/** One guild. Renders again only when that guild changes. */
export const useGuild = (guildId: string | null | undefined) =>
  useQuery({
    queryKey: guildKeys.list,
    queryFn: readGuilds,
    select: (guilds) => guilds.find((guild) => guild.id === guildId),
  }).data;

export const useGuildMembers = (guildId: string | undefined) =>
  useQuery({
    queryKey: guildKeys.members(guildId),
    queryFn: () => getGuildMembers(guildId!),
    enabled: Boolean(guildId),
  });

/** Guild invitations waiting for this user. */
export const useGuildInvites = () =>
  useQuery({
    queryKey: guildKeys.invites,
    queryFn: fromSnapshot((lists) => lists.guild_invites, getMyGuildInvites),
  });

/**
 * Our own change: show it at once, then ask what is true now. The promise is
 * for that second answer; await it only when the next step depends on it.
 */
function change<T>(queryKey: QueryKey, update: (rows: T[]) => T[]): Promise<void> {
  queryClient.setQueryData<T[]>(queryKey, (rows) => rows && update(rows));
  return readAgain(queryKey);
}

export const readGuildsAgain = () => readAgain(guildKeys.list);
export const readMembersAgain = (guildId: string) =>
  readAgain(guildKeys.members(guildId));

/** A guild the server just returned, new or changed. */
export const saveGuild = (guild: Guild) =>
  change<Guild>(guildKeys.list, (guilds) =>
    guilds.some((g) => g.id === guild.id)
      ? guilds.map((g) => (g.id === guild.id ? guild : g))
      : [...guilds, guild]
  );

export const dropGuild = (guildId: string) =>
  change<Guild>(guildKeys.list, (guilds) => guilds.filter((g) => g.id !== guildId));

/** A member the server just returned, e.g. after a role change. */
export const saveMember = (member: GuildMember) =>
  change<GuildMember>(guildKeys.members(member.guild_id), (members) =>
    members.map((m) => (m.user_id === member.user_id ? member : m))
  );

export const dropMember = (guildId: string, userId: string) =>
  change<GuildMember>(guildKeys.members(guildId), (members) =>
    members.filter((m) => m.user_id !== userId)
  );

const dropInvite = (inviteId: string) =>
  change<GuildInvite>(guildKeys.invites, (invites) =>
    invites.filter((invite) => invite.invite_id !== inviteId)
  );

export async function acceptInvite(invite: GuildInvite): Promise<void> {
  await postAcceptGuildInvite(invite.guild_id, invite.invite_id);
  void dropInvite(invite.invite_id);
  // Awaited: the caller goes straight into the guild, and `GuildLayout` sends
  // away anyone not in it.
  await readGuildsAgain();
}

export async function declineInvite(invite: GuildInvite): Promise<void> {
  await deleteGuildInvite(invite.guild_id, invite.invite_id);
  void dropInvite(invite.invite_id);
}

/** You joined or left a guild, or its channels changed. */
async function membershipChanged(guildId: string): Promise<void> {
  // Joining uses up any invite to the guild, also when another tab accepted it
  void readAgain(guildKeys.invites);
  // Marked before the wait: a newer read can cut this one short, and then the
  // list below is the old one
  const queryKey = guildKeys.members(guildId);
  // An older response would clear the stale flag while we wait for guilds.
  void queryClient.cancelQueries({ queryKey });
  void queryClient.invalidateQueries({
    queryKey,
    refetchType: "none",
  });
  await readGuildsAgain();
  // Not when the change was us being removed: its members are no longer ours
  const guilds = queryClient.getQueryData<Guild[]>(guildKeys.list);
  if (guilds?.some((guild) => guild.id === guildId)) {
    await readMembersAgain(guildId);
  }
}

eventBus.on(EventType.NOTIFICATION, (event: EventPayload) => {
  const metadata = event.metadata as
    | { action?: string; channels_changed?: boolean; guild_id?: string }
    | undefined;
  const guildId = metadata?.guild_id;

  if (
    metadata?.action === EventAction.GUILD_INVITE_RECEIVED ||
    metadata?.action === EventAction.GUILD_INVITE_REMOVED
  ) {
    void readAgain(guildKeys.invites);
  } else if (metadata?.action === EventAction.GUILD_UPDATED) {
    // Renamed, or someone's role or membership moved. The role may be yours.
    if (guildId) {
      void readGuildsAgain();
      void readMembersAgain(guildId);
    }
  } else if (metadata?.channels_changed && guildId) {
    void membershipChanged(guildId);
  }
});

// The snapshot has no member lists
onResync((snapshotApplied) => {
  void readAgain(snapshotApplied ? guildKeys.everyMembers : guildKeys.all);
});

onSnapshot(({ lists }) => {
  if (!lists) {
    void readGuildsAgain();
    void readAgain(guildKeys.invites);
    return;
  }
  setFromSnapshot(guildKeys.list, lists.guilds);
  setFromSnapshot(guildKeys.invites, lists.guild_invites);
});
