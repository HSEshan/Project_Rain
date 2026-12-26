import { useNavigate } from "react-router-dom";
import { FiArrowRight, FiPlus, FiUsers } from "react-icons/fi";
import { useGuildDialogs } from "./guildDialogs";
import { useGuildInvites, useGuilds } from "./queries";
import { useChannels } from "../shared/channelQueries";
import Avatar from "../shared/Avatar";
import { Button } from "../shared/Button";
import EmptyState from "../shared/EmptyState";
import ViewHeader from "../shared/ViewHeader";
import GuildInviteList from "./GuildInviteList";

/** Route element for /guild — the guild picker with nothing selected yet. */
export default function GuildsHome() {
  const { data: guilds = [], isPending, isLoadingError, refetch } = useGuilds();
  const { data: invites = [], isError: invitesFailed } = useGuildInvites();
  const setModalOpen = useGuildDialogs((state) => state.setModalOpen);
  const { data: allChannels = [] } = useChannels();
  const navigate = useNavigate();

  return (
    <div className="flex min-w-0 flex-1 flex-col bg-canvas">
      <ViewHeader
        icon={<FiUsers size={16} />}
        title="Guilds"
        actions={
          <Button
            size="sm"
            // With no guilds, the button in the empty list is the main one
            variant={guilds.length ? "primary" : "secondary"}
            icon={<FiPlus size={14} />}
            aria-label="Create guild"
            onClick={() => setModalOpen(true)}
          >
            <span className="hidden sm:inline">Create guild</span>
          </Button>
        }
      />

      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl px-4 py-6 sm:px-6 sm:py-8">
          {(invites.length > 0 || invitesFailed) && (
            <div className="mb-8">
              <GuildInviteList />
            </div>
          )}

          {isLoadingError ? (
            <EmptyState
              icon={<FiUsers size={22} />}
              title="Couldn't load your guilds"
              hint="The server didn't answer. Nothing has been lost."
              action={
                <Button onClick={() => void refetch()}>Try again</Button>
              }
            />
          ) : isPending ? (
            <div role="status" aria-label="Loading guilds" className="grid gap-3 sm:grid-cols-2">
              {[0, 1].map((i) => (
                <div
                  key={i}
                  className="h-[74px] rounded-card bg-surface motion-safe:animate-pulse"
                />
              ))}
            </div>
          ) : guilds.length === 0 ? (
            <EmptyState
              icon={<FiUsers size={22} />}
              title="No guilds yet"
              hint="A guild is a space with text and voice channels. Create one, or wait for an invitation to land here."
              action={
                <Button
                  variant="primary"
                  icon={<FiPlus size={14} />}
                  onClick={() => setModalOpen(true)}
                >
                  Create a guild
                </Button>
              }
            />
          ) : (
            <>
              <h2 className="mb-3 text-xs font-medium text-muted">
                Your guilds ({guilds.length})
              </h2>
              <div className="grid grid-cols-1 gap-2.5 sm:grid-cols-2">
                {guilds.map((guild) => {
                  const channels = allChannels.filter((c) => c.guild_id === guild.id);
                  return (
                    <button
                      key={guild.id}
                      onClick={() => navigate(`/guild/${guild.id}`)}
                      className="group flex items-center gap-3.5 rounded-card border border-line bg-surface p-4 text-left transition-colors hover:border-line-strong hover:bg-raised"
                    >
                      <Avatar
                        name={guild.name}
                        seed={guild.id}
                        src={guild.icon_url ?? null}
                        size="lg"
                      />
                      <span className="min-w-0 flex-1">
                        <span className="block truncate font-semibold text-white">
                          {guild.name}
                        </span>
                        <span className="mt-0.5 block truncate text-xs text-muted">
                          {guild.description || `${channels.length} channels`}
                        </span>
                      </span>
                      <FiArrowRight
                        size={16}
                        className="shrink-0 text-muted transition-transform group-hover:translate-x-0.5 group-hover:text-white"
                      />
                    </button>
                  );
                })}
              </div>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
