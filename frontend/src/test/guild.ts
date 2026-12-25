import { GuildMemberRole, GuildPermission, type Guild } from "../guild/types";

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
  created_at: "",
  updated_at: "",
  ...memberView,
  ...fields,
});
