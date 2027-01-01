import { cancelAccountRequests } from "./apiClientBase";
import { useMessageStore } from "./messageStore";
import { forgetUnseen } from "./unseenMessages";
import { useReadStore } from "./readStore";
import { useUserStore } from "./userStore";
import { useUiStore } from "./uiStore";
import { useGuildDialogs } from "../guild/guildDialogs";
import { useProfileStore } from "../profile/profileStore";
import { queryClient } from "./queryClient";
import { useVoiceStore } from "../voice/voiceStore";
import { useIncomingCallStore } from "../voice/incomingCall";
import { useGroupDMStore } from "../messages/groupDMStore";
import { useTourStore } from "../tour/tourStore";

/**
 * Drop every piece of per-account state. Call this on logout so the next
 * account that signs in on this tab never sees the previous one's data.
 */
export function resetAllStores() {
  cancelAccountRequests();
  useMessageStore.getState().clearAllMessages();
  forgetUnseen();
  useReadStore.getState().reset();
  useUserStore.getState().clearUsers();
  useGuildDialogs.getState().reset();
  useProfileStore.getState().close();
  queryClient.clear();
  useGroupDMStore.getState().reset();
  // A dialog left open would be waiting for the next account
  useUiStore.setState({ addFriendOpen: false, groupCreateOpen: false });
  // Also disconnects the SFU room — signing out must not leave a live mic
  useVoiceStore.getState().reset();
  useIncomingCallStore.getState().reset();
  // A tour left running would spotlight the login screen
  useTourStore.getState().end();
}
