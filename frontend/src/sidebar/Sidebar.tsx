import { useState } from "react";
import { useLocation, useNavigate } from "react-router-dom";
import { FiHome, FiLogOut, FiMessageCircle, FiUsers } from "react-icons/fi";
import { useAuth } from "../auth/AuthContext";
import { useWebSocket } from "../utils/WebsocketProvider";
import { useGuildStore } from "../guild/guildStore";
import { useFriendStore } from "../friends/friendStore";
import { resetAllStores } from "../shared/resetStores";
import { useChannelStore } from "../shared/channelStore";
import { useReadStore } from "../shared/readStore";
import { DIRECT_CHANNEL_TYPES } from "../shared/types";
import Avatar from "../shared/Avatar";
import ProfileTrigger from "../profile/ProfileTrigger";
import ConnectionDot from "../shared/ConnectionDot";
import Logo from "../landing_page/Logo";
import SideBarButton from "./SideBarButton";
import Modal from "../shared/Modal";
import { Button } from "../shared/Button";

/**
 * Primary navigation. A vertical rail from `lg` up, a bottom bar below it —
 * on a phone, thumb reach beats a left edge.
 */
export function Sidebar() {
  const { disconnect } = useWebSocket();
  const { logout, getCurrentUser } = useAuth();
  const location = useLocation();
  const navigate = useNavigate();

  const invites = useGuildStore((state) => state.invites);
  const friendRequests = useFriendStore((state) => state.friendRequests);
  // Conversations with something unread, plus requests waiting: both are
  // answered from the Messages page. It used to count requests alone, so it
  // read as an unread message that was not there.
  const reads = useReadStore((state) => state.reads);
  const channels = useChannelStore((state) => state.channels);
  const unreadDMs = Object.entries(reads).filter(
    ([id, read]) =>
      read.unread > 0 &&
      !!channels[id] &&
      DIRECT_CHANNEL_TYPES.includes(channels[id].type)
  ).length;
  const user = getCurrentUser();
  // Log out sits one slot from your avatar in the phone's bottom bar, so it
  // asks first. Signing back in is the only way to undo it.
  const [confirmLogout, setConfirmLogout] = useState(false);

  const handleLogout = () => {
    setConfirmLogout(false);
    disconnect();
    resetAllStores();
    logout();
    navigate("/login", { replace: true });
  };

  const destinations = [
    {
      to: "/home",
      label: "Home",
      tourId: "nav-home",
      icon: <FiHome size={19} />,
      active: location.pathname.startsWith("/home"),
      badge: 0,
      badgeLabel: "",
    },
    {
      to: "/dm",
      label: "Messages",
      tourId: "nav-messages",
      icon: <FiMessageCircle size={19} />,
      active: location.pathname.startsWith("/dm"),
      badge: unreadDMs + friendRequests.length,
      badgeLabel: [
        unreadDMs && `${unreadDMs} unread conversation${unreadDMs === 1 ? "" : "s"}`,
        friendRequests.length &&
          `${friendRequests.length} friend request${friendRequests.length === 1 ? "" : "s"}`,
      ]
        .filter(Boolean)
        .join(", "),
    },
    {
      to: "/guild",
      label: "Guilds",
      tourId: "nav-guilds",
      icon: <FiUsers size={19} />,
      active: location.pathname.startsWith("/guild"),
      badge: invites.length,
      badgeLabel: invites.length
        ? `${invites.length} guild invite${invites.length === 1 ? "" : "s"}`
        : "",
    },
  ];

  return (
    <>
    <nav
      aria-label="Primary"
      className="fixed inset-x-0 bottom-0 z-40 flex h-16 shrink-0 items-center justify-around border-t border-white/[0.06] bg-ink-900/95 px-2 backdrop-blur-xl lg:static lg:h-auto lg:w-[68px] lg:flex-col lg:justify-start lg:gap-2 lg:border-r lg:border-t-0 lg:py-4"
    >
      <div className="hidden lg:mb-2 lg:block">
        <Logo size={26} withText={false} />
      </div>

      {destinations.map((destination) => (
        <SideBarButton
          key={destination.to}
          to={destination.to}
          label={
            destination.badgeLabel
              ? `${destination.label}, ${destination.badgeLabel}`
              : destination.label
          }
          tooltip={destination.label}
          active={destination.active}
          badge={destination.badge}
          tourId={destination.tourId}
        >
          {destination.icon}
        </SideBarButton>
      ))}

      {/* Account block: rail foot on desktop, one more bottom-bar slot on mobile.
          Rendered twice rather than once with responsive classes because the
          two layouts want different children, not a different arrangement. */}
      <div className="hidden lg:mt-auto lg:flex lg:flex-col lg:items-center lg:gap-3">
        <ConnectionDot />
        {/* The rail foot is where people look for their own account, so this is
            the one profile trigger that opens the card on yourself. */}
        <ProfileTrigger
          userId={user?.id}
          label="Your profile"
          className="rounded-full"
        >
          <Avatar name={user?.username} seed={user?.id} size="sm" />
        </ProfileTrigger>
        <SideBarButton
          label="Log out"
          onClick={() => setConfirmLogout(true)}
          destructive
        >
          <FiLogOut size={18} />
        </SideBarButton>
      </div>

      {/* The bar is the only chrome a phone has, so your own profile needs a
          slot here too, or your bio can only be edited from a desktop. */}
      <ProfileTrigger
        userId={user?.id}
        label="Your profile"
        className="flex h-11 w-11 items-center justify-center rounded-full lg:hidden"
      >
        <Avatar name={user?.username} seed={user?.id} size="sm" />
      </ProfileTrigger>
      <span className="lg:hidden">
        <SideBarButton
          label="Log out"
          onClick={() => setConfirmLogout(true)}
          destructive
        >
          <FiLogOut size={19} />
        </SideBarButton>
      </span>
    </nav>

      {/* Outside the nav: its backdrop-filter makes it the containing block
          for fixed children, which would shrink the dialog into the bar. */}
      <Modal
        isOpen={confirmLogout}
        onClose={() => setConfirmLogout(false)}
        title="Log out?"
        description={
          user?.username
            ? `You'll need to sign in again as ${user.username}.`
            : "You'll need to sign in again."
        }
      >
        <div className="flex justify-end gap-2">
          <Button variant="ghost" onClick={() => setConfirmLogout(false)}>
            Cancel
          </Button>
          <Button variant="danger" onClick={handleLogout} autoFocus>
            Log out
          </Button>
        </div>
      </Modal>
    </>
  );
}
