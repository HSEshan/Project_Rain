import { create } from "zustand";

/** Which guild dialog is open, and for which guild. Guild data is in `queries.ts`. */
interface GuildDialogs {
  modalOpen: boolean;
  setModalOpen: (modalOpen: boolean) => void;
  channelModalGuildId: string | null;
  setChannelModalGuildId: (guildId: string | null) => void;
  inviteModalGuildId: string | null;
  setInviteModalGuildId: (guildId: string | null) => void;
  inviteInboxOpen: boolean;
  setInviteInboxOpen: (open: boolean) => void;
  settingsModalGuildId: string | null;
  setSettingsModalGuildId: (guildId: string | null) => void;
  reset: () => void;
}

const closed = {
  modalOpen: false,
  channelModalGuildId: null,
  inviteModalGuildId: null,
  inviteInboxOpen: false,
  settingsModalGuildId: null,
};

export const useGuildDialogs = create<GuildDialogs>((set) => ({
  ...closed,
  setModalOpen: (modalOpen) => set({ modalOpen }),
  setChannelModalGuildId: (guildId) => set({ channelModalGuildId: guildId }),
  setInviteModalGuildId: (guildId) => set({ inviteModalGuildId: guildId }),
  setInviteInboxOpen: (open) => set({ inviteInboxOpen: open }),
  setSettingsModalGuildId: (guildId) => set({ settingsModalGuildId: guildId }),
  reset: () => set(closed),
}));
