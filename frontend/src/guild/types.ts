import type { components } from "../generated/api";

/** What the server may allow a member to do. Values as rest_api sends them. */
export { GuildPermission } from "../generated/api";

/** assignable_roles lists the roles you can grant, lowest first. */
export type Guild = components["schemas"]["GuildResponse"];

export { GuildMemberRole } from "../generated/api";

/** below_me means you outrank them. Always false for yourself. */
export type GuildMember = components["schemas"]["GuildMemberResponse"];
