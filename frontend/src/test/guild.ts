import { GuildMemberRole, GuildPermission, type Guild, type GuildMember } from "../guild/types";
import { guildKeys } from "../guild/queries";
import { queryClient } from "../shared/queryClient";

/** What rest_api sends an owner, an admin and a member. */
export const ownerView = {
  my_permissions: Object.values(GuildPermission),
  assignable_roles: [
    GuildMemberRole.MEMBER,
    GuildMemberRole.MODERATOR,
    GuildMemberRole.ADMIN,
  ],
};
export const adminView = {
  ...ownerView,
  my_permissions: ownerView.my_permissions.filter(
    (permission) =>
      permission !== GuildPermission.DELETE_GUILD &&
      permission !== GuildPermission.TRANSFER_OWNERSHIP
  ),
};
export const memberView = {
  my_permissions: [GuildPermission.INVITE],
  assignable_roles: [],
};

export const guildFixture = (fields: Partial<Guild> = {}): Guild => ({
  id: "g",
  name: "G",
  description: "",
  owner_id: "owner",
  icon_url: null,
  created_at: "",
  updated_at: "",
  ...memberView,
  ...fields,
});

/** Lists as if just read, so a component shows them without a request. */
export const seedGuilds = (guilds: Guild[]) =>
  queryClient.setQueryData(guildKeys.list, guilds);
export const seedMembers = (guildId: string, members: GuildMember[]) =>
  queryClient.setQueryData(guildKeys.members(guildId), members);
