---
paths:
  - "backend/rest_api/src/user/**"
  - "backend/rest_api/src/friendship/**"
  - "backend/rest_api/src/channel/**"
  - "backend/rest_api/src/guild/**"
  - "frontend/src/friends/**"
  - "frontend/src/guild/**"
  - "frontend/src/profile/**"
  - "frontend/src/messages/**"
---

# People, DMs, group DMs and guilds

## People, DMs and group DMs

- `GET /users/{id}/profile` is scoped to the viewer: `friend_state`, the shared
  DM, mutual guilds; never an email. `PATCH /users/me` is the only self-edit
  route (no `{id}` to get wrong) and reads `model_fields_set`, so a missing field
  is not a cleared one. A bio is plain text, never HTML, normalised then measured
  against `BIO_MAX_LENGTH` (190, in `libs.db` beside the column); empty is null.
- Group DMs: 3 to 10 people (`MAX_GROUP_DM_MEMBERS`), **you can only add your own
  friends**, and there is no "remove member" (leaving is the only exit). The owner
  exists only to inherit: on leaving, the longest-standing member
  (`joined_at`) takes over; the last member out deletes the channel (see `delete_channels` below), and its
  messages. `GROUP_DM_UPDATED` goes to the others without `channels_changed`; the
  person joining or leaving gets `channels_changed`.
- Avatar and guild icon changes publish (`USER_UPDATED` with the new URL, to
  everyone sharing a channel; `GUILD_UPDATED`). A bio change publishes nothing;
  the card refetches on open.

## Guilds

- `libs/permissions.py` is the whole policy, pure and tested
  against every role; call sites use `GuildRepository.require_permission`.
  The client holds no copy: guild responses carry `my_permissions` and
  `assignable_roles`, member rows carry `below_me`, all for the reader. Don't
  compare roles in the frontend.
- Member talks and invites; moderator removes and bans; admin runs channels,
  name, icon and roles; only the owner deletes the guild or transfers it. The
  owner is `Guild.owner_id` (they also hold an `ADMIN` row), so rank compares go
  through `Standing`. **You act only on someone you strictly outrank.**
- Non-member is 404, member without the permission is 403.
- `GuildRepository.join_guild` is the one way in (personal invite or link), and
  holds the ban check. Bans are a table (`GuildBan`), not a member status.
  Invite links: 96 random bits, rate limited, every unusable code the same 404,
  a use spent by one conditional `UPDATE`. `/invite/:code` is outside
  `RequireAuth`; a signed-out visitor's code waits in `sessionStorage`.
- Removing or banning someone ends the links they made; the owner cannot leave.
  Losing a channel puts you out of its LiveKit room (`voice/room_service.py`,
  best effort after commit).
- **Deleting a guild or channel is soft** (`deleted_at`). Memberships, invites and
  links go at once, and that is what hides it: every read, send and call checks a
  membership. **A lookup of a guild or channel that does not go through a
  membership must filter `deleted_at`** (`lock_guild`, `lock_channel`,
  `get_guild_channels`, `allocate_seqs`, the demo seeder do). `src/channel/purge.py`
  removes the content after 7 days, only where `PURGE_DELETED` is set. The demo
  reset uses `erase_channels`, for good. To restore by hand: clear `deleted_at` on
  the guild and its channels, and put the owner back in `guild_members` and
  `channel_members`; other members have to join again.
- `GuildInvite.inviter_id` is nullable and was not backfilled: outer join it.
- Client: `useGuilds()` with data and not fetching tells "not a member" from "not known yet";
  `acceptInvite` fetches guilds before returning. A modal opened from a
  transformed drawer mounts outside it.
- **A guild change by one member that affects others calls `audit.record`** in its own transaction, after the locks and only if something changed. Never put message text or people's names in `details`: names are read from `users`, so a deleted account is not named. Add the sentence to `frontend/src/guild/auditText.ts`.
