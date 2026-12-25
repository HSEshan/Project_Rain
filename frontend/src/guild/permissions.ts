import type { Guild, GuildPermission } from "./types";

/**
 * What to show. The server decides who may do what and sends the answer with
 * each guild; it also checks every action. No answer counts as no.
 */
export const can = (guild: Guild | undefined, permission: GuildPermission) =>
  guild?.my_permissions?.includes(permission) ?? false;
