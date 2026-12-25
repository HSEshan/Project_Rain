import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { useChannelStore } from "../shared/channelStore";
import { useReadStore } from "../shared/readStore";
import { useUiStore } from "../shared/uiStore";
import { Queries } from "../test/queries";
import { ChannelType } from "../shared/types";
import { MessageSidebar } from "./MessageSidebar";

vi.mock("../friends/apiClient", () => ({ getUserFriendRequests: async () => [] }));

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  useChannelStore.setState(useChannelStore.getInitialState());
  useReadStore.setState(useReadStore.getInitialState());
  useUiStore.setState(useUiStore.getInitialState());
});

function renderSidebar() {
  const channels = Array.from({ length: 30 }, (_, i) => ({
    id: String(i), name: "Group " + i, type: ChannelType.GROUP_DM,
    created_at: "2026-01-01T00:00:00Z",
  }));
  useChannelStore.setState({
    channels: Object.fromEntries(channels.map((channel) => [channel.id, channel])),
  });
  const participants = vi.spyOn(useChannelStore.getState(), "getParticipants");
  render(<MemoryRouter><MessageSidebar /></MemoryRouter>, { wrapper: Queries });
  return participants.mockClear();
}

it("skips DM rows for guild reads but updates DM badges and order", () => {
  const participants = renderSidebar();
  const read = {
    lastReadSeq: 0, newestSeq: 1, unread: 1, lastMessageAt: "2026-01-02T00:00:00Z",
  };
  act(() => useReadStore.setState({ reads: { guildChannel: read } }));
  expect(participants).toHaveBeenCalledTimes(0);
  act(() => useReadStore.setState({ reads: { "9": read } }));
  const first = screen.getAllByRole("link")[1];
  expect(first.getAttribute("aria-label")).toBe("Group 9, 1 unread message");
});

it("skips DM rows when opening the group dialog", () => {
  const participants = renderSidebar();
  act(() => useUiStore.getState().setGroupCreateOpen(true));
  expect(participants).toHaveBeenCalledTimes(0);
});
