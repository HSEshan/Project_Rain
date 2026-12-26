import { useState } from "react";
import { FiCheck, FiUserPlus, FiX } from "react-icons/fi";
import { requestAnswered, useIncomingRequests } from "./queries";
import { useUserStore } from "../shared/userStore";
import { readChannelsAgain } from "../shared/channelQueries";
import { acceptFriendRequest, rejectFriendRequest } from "./apiClient";
import { errorText } from "../shared/errors";
import Avatar from "../shared/Avatar";
import EmptyState from "../shared/EmptyState";

export default function FriendRequestList() {
  const { data: friendRequests = [] } = useIncomingRequests();
  const { getUser: getUserFromStore } = useUserStore();
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState("");

  const handleAccept = async (id: string) => {
    setBusy(id);
    setError("");
    try {
      await acceptFriendRequest(id);
      // The DM comes with the friendship
      await Promise.all([requestAnswered(id), readChannelsAgain()]);
    } catch (err) {
      setError(errorText(err, "Could not accept that request."));
    } finally {
      setBusy(null);
    }
  };

  const handleReject = async (id: string) => {
    setBusy(id);
    setError("");
    try {
      await rejectFriendRequest(id);
      await requestAnswered(id);
    } catch (err) {
      setError(errorText(err, "Could not reject that request."));
    } finally {
      setBusy(null);
    }
  };

  if (friendRequests.length === 0) {
    return (
      <EmptyState
        icon={<FiUserPlus size={22} />}
        title="No incoming requests"
        hint="When someone adds you, their request lands here in real time."
      />
    );
  }

  return (
    <div className="space-y-1.5">
      {error && (
        <p role="alert" className="rounded-control border border-danger/25 bg-danger/10 px-3.5 py-2.5 text-sm text-danger">
          {error}
        </p>
      )}
      {friendRequests.map((request) => {
        const name =
          getUserFromStore(request.from_user_id)?.username ?? "…";
        return (
          <div
            key={request.id}
            className="flex items-center gap-3 rounded-card border border-line bg-surface px-4 py-3"
          >
            <Avatar name={name} seed={request.from_user_id} />
            <span className="min-w-0 flex-1">
              <span className="block truncate font-medium text-mist">
                {name}
              </span>
              <span className="text-xs text-muted">
                Sent you a friend request
              </span>
            </span>
            <button
              onClick={() => void handleAccept(request.id)}
              disabled={busy !== null}
              aria-label={`Accept request from ${name}`}
              className="flex h-9 w-9 items-center justify-center rounded-control bg-line text-white transition-colors hover:bg-line-strong disabled:opacity-40"
            >
              <FiCheck size={16} />
            </button>
            <button
              onClick={() => void handleReject(request.id)}
              disabled={busy !== null}
              aria-label={`Reject request from ${name}`}
              className="flex h-9 w-9 items-center justify-center rounded-control bg-raised text-fog transition-colors hover:bg-danger/20 hover:text-danger disabled:opacity-40"
            >
              <FiX size={16} />
            </button>
          </div>
        );
      })}
    </div>
  );
}
