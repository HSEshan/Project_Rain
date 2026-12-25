import type { AuditEntry } from "./apiClient";

const GONE = "a deleted account";

/** What happened, as a sentence that follows the name of who did it. */
export function auditText({ action, target_username, details }: AuditEntry): string {
  const target = target_username ?? GONE;
  switch (action) {
    case "member_kicked":
      return `removed ${target}`;
    case "member_banned":
      return `banned ${target}`;
    case "ban_lifted":
      return `lifted the ban on ${target}`;
    case "role_changed":
      return `changed ${target} from ${details.from} to ${details.to}`;
    case "ownership_transferred":
      return `made ${target} the owner`;
    case "guild_renamed":
      return `renamed the guild from ${details.from} to ${details.to}`;
    case "description_changed":
      return "changed the description";
    case "icon_changed":
      return "changed the guild icon";
    case "icon_removed":
      return "removed the guild icon";
    case "channel_created":
      return `created the channel ${details.channel}`;
    case "channel_deleted":
      return `deleted the channel ${details.channel}`;
    case "invite_link_revoked":
      return `revoked an invite link made by ${target}`;
    case "message_deleted":
      return `deleted a message by ${target} in ${details.channel}`;
    default:
      // An action this tab is too old to know still shows
      return action.replaceAll("_", " ");
  }
}

export const auditActor = (entry: AuditEntry) =>
  entry.actor_username ?? "A deleted account";
