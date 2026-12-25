import { QueryClientProvider } from "@tanstack/react-query";
import { Outlet } from "react-router-dom";
import { queryClient } from "./shared/queryClient";
import { WebSocketProvider } from "./utils/WebsocketProvider";
import { Sidebar } from "./sidebar/Sidebar";
import AppInitializer from "./utils/AppInitializer";
import AddFriendModal from "./friends/AddFriendModal";
import GuildCreateModal from "./guild/GuildCreateModal";
import GuildChannelCreateModal from "./guild/GuildChannelCreateModal";
import GuildInviteModal from "./guild/GuildInviteModal";
import GuildSettingsModal from "./guild/GuildSettingsModal";
import GuildInviteInboxModal from "./guild/GuildInviteInboxModal";
import TourOverlay from "./tour/TourOverlay";
import GroupDMCreateModal from "./messages/GroupDMCreateModal";
import ProfileCard from "./profile/ProfileCard";
import SessionWatch from "./auth/SessionWatch";
import CallDock from "./voice/CallDock";
import IncomingCallBanner from "./voice/IncomingCallBanner";

/** The signed-in shell: socket, rail, the routed page, and every modal. */
export function MainLayout() {
  return (
    <QueryClientProvider client={queryClient}>
      <div className="flex h-[100dvh] overflow-hidden bg-ink-950 text-ink-100">
        <AppInitializer />
        <WebSocketProvider>
          {/* Inside the provider because it disconnects the socket, and inside
              the router because it navigates. */}
          <SessionWatch />
          <Sidebar />

          {/* The rail is a fixed bottom bar below `lg`, so it is out of flow and
              the content needs its own room at the bottom. */}
          <div className="flex min-w-0 flex-1 flex-col pb-16 lg:pb-0">
            <div className="flex min-h-0 min-w-0 flex-1">
              <Outlet />
            </div>
            {/* Under every route, so a call can be muted or ended from anywhere,
                not only from the page that started it. */}
            <CallDock />
          </div>

          {/* Single mount point: every modal is driven by store state, so any
              component can open one without mounting its own copy. */}
          <AddFriendModal />
          <GuildCreateModal />
          <GuildChannelCreateModal />
          <GuildInviteModal />
          <GuildSettingsModal />
          <GuildInviteInboxModal />
          <GroupDMCreateModal />
          {/* Opened from anywhere a username appears, so it mounts with the
              other modals rather than inside any one view. */}
          <ProfileCard />
          {/* A call ringing for you, over whatever page you are on. */}
          <IncomingCallBanner />

          {/* Above the modals: it spotlights the app chrome, so it has to be
              able to dim anything that is already open. */}
          <TourOverlay />
        </WebSocketProvider>
      </div>
    </QueryClientProvider>
  );
}
