import { useNavigate, useSearchParams } from "react-router-dom";
import { FiMessageCircle, FiUserPlus, FiUsers } from "react-icons/fi";
import { useFriends, useIncomingRequests, useOutgoingRequests } from "./queries";
import { useFindDM } from "../shared/channelQueries";
import { useUserStore } from "../shared/userStore";
import { useUiStore } from "../shared/uiStore";
import FriendRequestList from "./FriendRequestList";
import Avatar from "../shared/Avatar";
import ProfileTrigger from "../profile/ProfileTrigger";
import Badge from "../shared/Badge";
import { Button } from "../shared/Button";
import EmptyState from "../shared/EmptyState";
import ViewHeader from "../shared/ViewHeader";

type Tab = "all" | "incoming" | "sent";
const TABS: Tab[] = ["all", "incoming", "sent"];

/** Landing panel for /dm — friends, incoming requests and outgoing requests. */
export default function FriendsPage() {
  const friendList = useFriends();
  const incoming = useIncomingRequests();
  const outgoing = useOutgoingRequests();
  const { data: friends = [] } = friendList;
  const { data: outgoingRequests = [] } = outgoing;
  const findDM = useFindDM();
  const setAddFriendOpen = useUiStore((state) => state.setAddFriendOpen);
  const { getUser: getUserFromStore } = useUserStore();
  const navigate = useNavigate();
  // The tab lives in the URL, so Home can link straight to Incoming and Back
  // returns to the tab you were on.
  const [params, setParams] = useSearchParams();
  const requested = params.get("tab") as Tab | null;
  const tab: Tab = requested && TABS.includes(requested) ? requested : "all";
  const requests = tab === "incoming" ? incoming : outgoing;
  const setTab = (next: Tab) =>
    setParams(next === "all" ? {} : { tab: next }, { replace: false });

  const openDM = (userId: string) => {
    const channel = findDM(userId);
    if (channel) navigate(`/dm/${channel.id}`);
  };

  const tabs: { id: Tab; label: string; count: number }[] = [
    { id: "all", label: "All", count: friends.length },
    { id: "incoming", label: "Incoming", count: incoming.data?.length ?? 0 },
    { id: "sent", label: "Sent", count: outgoingRequests.length },
  ];

  return (
    <div className="flex min-w-0 flex-1 flex-col bg-canvas">
      <ViewHeader
        icon={<FiUsers size={16} />}
        title="Friends"
        actions={
          <Button
            size="sm"
            // With no friends, the button in the empty list is the main one
            variant={friends.length ? "primary" : "secondary"}
            icon={<FiUserPlus size={14} />}
            aria-label="Add friend"
            onClick={() => setAddFriendOpen(true)}
          >
            <span className="hidden sm:inline">Add friend</span>
          </Button>
        }
      />

      <div className="flex shrink-0 gap-1 border-b border-line px-3 sm:px-6">
        {tabs.map((item) => (
          <button
            key={item.id}
            onClick={() => setTab(item.id)}
            aria-current={tab === item.id ? "page" : undefined}
            className={`relative flex items-center gap-2 px-3 py-3 text-sm transition-colors ${
              tab === item.id
                ? "text-white"
                : "text-muted hover:text-mist"
            }`}
          >
            {item.label}
            {item.id === "incoming" ? (
              <Badge count={item.count} />
            ) : (
              <span className="text-xs text-muted">{item.count}</span>
            )}
            {tab === item.id && (
              <span className="absolute inset-x-2 -bottom-px h-0.5 rounded-full bg-white" />
            )}
          </button>
        ))}
      </div>

      <div className="flex-1 overflow-y-auto">
        <div className="mx-auto w-full max-w-3xl px-4 py-6 sm:px-6">
          {tab === "all" &&
            (friendList.isPending ? (
              <div role="status" aria-label="Loading friends" className="space-y-1.5">
                {[0, 1, 2].map((i) => (
                  <div
                    key={i}
                    className="h-[62px] rounded-card bg-surface motion-safe:animate-pulse"
                  />
                ))}
              </div>
            ) : friendList.isLoadingError ? (
              <EmptyState
                icon={<FiUsers size={22} />}
                title="Couldn't load your friends"
                hint="The server didn't answer. Nothing has been lost."
                action={
                  <Button onClick={() => void friendList.refetch()}>Try again</Button>
                }
              />
            ) : friends.length === 0 ? (
              <EmptyState
                icon={<FiUsers size={22} />}
                title="No friends yet"
                hint="Add someone by their username. Once they accept, a direct message channel opens for both of you."
                action={
                  <Button
                    variant="primary"
                    icon={<FiUserPlus size={14} />}
                    onClick={() => setAddFriendOpen(true)}
                  >
                    Add a friend
                  </Button>
                }
              />
            ) : (
              <ul className="space-y-1.5">
                {friends.map((friend) => {
                  const channel = findDM(friend.id);
                  return (
                    <li
                      key={friend.id}
                      className="group flex items-center gap-3 rounded-card border border-line bg-surface px-4 py-3 transition-colors hover:border-line-strong hover:bg-raised"
                    >
                      <ProfileTrigger
                        userId={friend.id}
                        className="flex min-w-0 flex-1 items-center gap-3 text-left"
                      >
                        <Avatar name={friend.username} seed={friend.id} />
                        <span className="min-w-0 flex-1 truncate font-medium text-mist">
                          {friend.username}
                        </span>
                      </ProfileTrigger>
                      <Button
                        size="sm"
                        icon={<FiMessageCircle size={14} />}
                        onClick={() => openDM(friend.id)}
                        disabled={!channel}
                        title={channel ? "Open DM" : "DM channel not ready yet"}
                      >
                        Message
                      </Button>
                    </li>
                  );
                })}
              </ul>
            ))}

          {tab !== "all" && requests.isPending && (
            <p role="status">Loading friend requests...</p>
          )}
          {tab !== "all" && requests.isError && (
            <div role="alert" className="flex items-center gap-3 text-sm text-danger">
              Could not load friend requests.
              <Button size="sm" onClick={() => void requests.refetch()}>Try again</Button>
            </div>
          )}
          {tab === "incoming" && incoming.data && (
            <FriendRequestList />
          )}

          {tab === "sent" && outgoing.data &&
            (outgoingRequests.length === 0 ? (
              <EmptyState
                icon={<FiUserPlus size={22} />}
                title="Nothing pending"
                hint="Requests you send appear here until they are accepted."
              />
            ) : (
              <ul className="space-y-1.5">
                {outgoingRequests.map((request) => (
                  <li
                    key={request.id}
                    className="flex items-center gap-3 rounded-card border border-line bg-surface px-4 py-3"
                  >
                    <Avatar
                      name={getUserFromStore(request.to_user_id)?.username}
                      seed={request.to_user_id}
                      size="sm"
                    />
                    <span className="min-w-0 flex-1 truncate text-sm text-mist">
                      {getUserFromStore(request.to_user_id)?.username ?? "…"}
                    </span>
                    <span className="rounded-full border border-line px-2.5 py-1 text-[11px] text-muted">
                      Pending
                    </span>
                  </li>
                ))}
              </ul>
            ))}
        </div>
      </div>
    </div>
  );
}
