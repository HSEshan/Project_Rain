import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { seedChannels } from "../test/channels";
import { useUserStore } from "../shared/userStore";
import { useReadStore } from "../shared/readStore";
import { useUiStore } from "../shared/uiStore";
import { Queries } from "../test/queries";
import { ChannelType } from "../shared/types";
import { MessageSidebar } from "./MessageSidebar";

vi.mock("../friends/apiClient", () => ({ getUserFriendRequests: async () => [] }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  useReadStore.setState(useReadStore.getInitialState());
  useUiStore.setState(useUiStore.getInitialState());
});

function renderSidebar() {
  const channels = Array.from({ length: 30 }, (_, i) => ({
    id: String(i), name: "Group " + i, type: ChannelType.GROUP_DM,
    description: null, owner_id: null, guild_id: null,
    created_at: "2026-01-01T00:00:00Z",
  }));
  seedChannels(channels, Object.fromEntries(channels.map(({ id }) => [id, ["ada"]])));
  // Asked for once per row drawn
  const names = vi.spyOn(useUserStore.getState(), "getUser");
  render(<MemoryRouter><MessageSidebar /></MemoryRouter>, { wrapper: Queries });
  return names.mockClear();
}

it("skips DM rows for guild reads but updates DM badges and order", () => {
  const names = renderSidebar();
  const read = {
    lastReadSeq: 0, newestSeq: 1, unread: 1, lastMessageAt: "2026-01-02T00:00:00Z",
  };
  act(() => useReadStore.setState({ reads: { guildChannel: read } }));
  expect(names).toHaveBeenCalledTimes(0);
  act(() => useReadStore.setState({ reads: { "9": read } }));
  const first = screen.getAllByRole("link")[1];
  expect(first.getAttribute("aria-label")).toBe("Group 9, 1 unread message");
});

it("skips DM rows when opening the group dialog", () => {
  const names = renderSidebar();
  act(() => useUiStore.getState().setGroupCreateOpen(true));
  expect(names).toHaveBeenCalledTimes(0);
});
