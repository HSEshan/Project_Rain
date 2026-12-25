/** What the server may allow a member to do. Values as rest_api sends them. */
export enum GuildPermission {
  INVITE = "invite",
  KICK = "kick",
  MANAGE_MESSAGES = "manage_messages",
  MANAGE_CHANNELS = "manage_channels",
  MANAGE_GUILD = "manage_guild",
  MANAGE_ROLES = "manage_roles",
  VIEW_AUDIT_LOG = "view_audit_log",
  DELETE_GUILD = "delete_guild",
  TRANSFER_OWNERSHIP = "transfer_ownership",
}

export type Guild = {
  id: string;
  name: string;
  description: string;
  owner_id: string;
  /** Null for most guilds; the letter icon is the common case. */
  icon_url?: string | null;
  created_at: string;
  updated_at: string;
  my_permissions: GuildPermission[];
  /** The roles you may give to people below you, lowest first. */
  assignable_roles: GuildMemberRole[];
};

export enum GuildMemberRole {
  ADMIN = "admin",
  MODERATOR = "moderator",
  MEMBER = "member",
}

export type GuildMember = {
  guild_id: string;
  user_id: string;
  status: string;
  role: GuildMemberRole;
  /** You outrank them, so may act on them. Never true of yourself. */
  below_me: boolean;
};
