import { useEffect, useState } from "react";
import { FiMoreVertical, FiX } from "react-icons/fi";
import { useGuild, useGuildMembers } from "./queries";
import { useUserStore } from "../shared/userStore";
import { useDrawer } from "../shared/useDrawer";
import { useUiStore } from "../shared/uiStore";
import { GuildMemberRole, GuildPermission, type GuildMember } from "./types";
import { can } from "./permissions";
import GuildMemberModal from "./GuildMemberModal";
import Avatar from "../shared/Avatar";
import ProfileTrigger from "../profile/ProfileTrigger";

function RoleBadge({ label }: { label: string }) {
  return (
    <span className="rounded-control bg-line px-1.5 py-0.5 text-[10px] font-medium text-mist">
      {label}
    </span>
  );
}

/**
 * Guild members. A permanent third column from `xl` up; below that it is a
 * drawer opened from the channel header, because three columns do not fit on a
 * laptop, let alone a phone.
 */
export default function GuildMembersBar({ guildId }: { guildId: string }) {
  const { getUser: getUserFromStore, fetchUsers } = useUserStore();
  const { membersOpen, setMembersOpen } = useUiStore();
  const drawer = useDrawer<HTMLElement>(membersOpen, () => setMembersOpen(false));
  const { data: members = [] } = useGuildMembers(guildId);
  const guild = useGuild(guildId);
  const canManageSomeone =
    can(guild, GuildPermission.KICK) ||
    can(guild, GuildPermission.MANAGE_ROLES);
  const [selection, setSelection] = useState<{ guildId: string; userId: string } | null>(null);
  // Looked up rather than held, so the modal shows the row as it is now
  const canManage = (member: GuildMember) =>
    canManageSomeone && member.below_me;
  const managing = members.find((m) =>
    m.guild_id === selection?.guildId && m.user_id === selection.userId && canManage(m)
  );

  useEffect(() => {
    if (!managing) setSelection(null);
  }, [managing]);

  useEffect(() => {
    if (members.length > 0) fetchUsers(members.map((m) => m.user_id));
  }, [members, fetchUsers]);

  // The owner holds an admin row, so the column has to be asked first
  const isOwner = (m: GuildMember) => guild?.owner_id === m.user_id;
  const owners = members.filter(isOwner);
  const others = members.filter((m) => !isOwner(m));
  const admins = others.filter((m) => m.role === GuildMemberRole.ADMIN);
  const moderators = others.filter((m) => m.role === GuildMemberRole.MODERATOR);
  const rest = others.filter((m) => m.role === GuildMemberRole.MEMBER);

  const group = (label: string, list: typeof members) =>
    list.length > 0 && (
      <div key={label}>
        <p className="px-2 pb-1 pt-3 text-xs font-medium text-muted">
          {label} ({list.length})
        </p>
        <ul className="space-y-0.5">
          {list.map((member) => (
            <li key={member.user_id} className="flex items-center">
              <ProfileTrigger
                userId={member.user_id}
                className="flex min-w-0 flex-1 items-center gap-2.5 rounded-control px-2 py-1.5 text-left transition-colors hover:bg-raised"
              >
                <Avatar
                  name={getUserFromStore(member.user_id)?.username}
                  seed={member.user_id}
                  size="sm"
                />
                <span className="min-w-0 flex-1 truncate text-sm text-mist">
                  {getUserFromStore(member.user_id)?.username ?? "…"}
                </span>
                {isOwner(member) ? (
                  <RoleBadge label="owner" />
                ) : member.role === GuildMemberRole.ADMIN ? (
                  <RoleBadge label="admin" />
                ) : member.role === GuildMemberRole.MODERATOR ? (
                  <RoleBadge label="mod" />
                ) : null}
              </ProfileTrigger>
              {canManage(member) && (
                  <button
                    onClick={() => setSelection({ guildId, userId: member.user_id })}
                    aria-label={`Manage ${
                      getUserFromStore(member.user_id)?.username ?? "member"
                    }`}
                    className="shrink-0 rounded-control p-1.5 text-muted transition-colors hover:bg-raised hover:text-white"
                  >
                    <FiMoreVertical size={14} />
                  </button>
                )}
            </li>
          ))}
        </ul>
      </div>
    );

  return (
    <>
      {membersOpen && (
        <div
          className="fixed inset-0 z-30 bg-canvas/70 animate-fade-in xl:hidden"
          onClick={() => setMembersOpen(false)}
          role="presentation"
        />
      )}

      {/* `invisible` when closed, or Tab walks through rows that are off screen */}
      <aside
        ref={drawer}
        tabIndex={-1}
        aria-label="Members"
        className={`fixed inset-y-0 right-0 z-40 flex w-64 shrink-0 flex-col border-l border-line bg-surface px-2 pb-4 duration-300 ease-out focus-visible:ring-0 focus-visible:ring-offset-0 xl:visible xl:static xl:z-auto xl:translate-x-0 xl:bg-surface ${
          membersOpen
            ? "translate-x-0 transition-transform"
            : "invisible translate-x-full transition-[transform,visibility]"
        }`}
      >
        <div className="flex h-14 shrink-0 items-center justify-between px-2">
          <span className="text-sm font-semibold text-white">Members</span>
          <button
            onClick={() => setMembersOpen(false)}
            aria-label="Close members"
            className="rounded-control p-2 text-muted hover:bg-raised hover:text-white xl:hidden"
          >
            <FiX size={16} />
          </button>
        </div>

        <div className="flex-1 overflow-y-auto">
          {group("Owner", owners)}
          {group("Admins", admins)}
          {group("Moderators", moderators)}
          {group("Members", rest)}
        </div>
      </aside>

      {/* Outside the aside: it is transformed, which would make a `fixed`
          modal position against the drawer instead of the viewport. */}
      {managing && (
        <GuildMemberModal
          guildId={guildId}
          member={managing}
          onClose={() => setSelection(current => current === selection ? null : current)}
        />
      )}
    </>
  );
}
