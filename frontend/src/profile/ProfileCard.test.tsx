import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import ProfileCard from "./ProfileCard";
import { useProfileStore } from "./profileStore";
import { FriendState } from "./apiClient";
import { resetAllStores } from "../shared/resetStores";
import { notify } from "../test/notify";

const load = vi.fn();
const send = vi.fn();
vi.mock("./apiClient", async (original) => ({
  ...await original<typeof import("./apiClient")>(),
  getUserProfile: () => load(),
}));
vi.mock("../friends/apiClient", () => ({ createFriendRequest: () => send() }));

const other = {
  id: "other", username: "Other", avatar_url: null, bio: null,
  created_at: "2025-01-01", friend_state: FriendState.NONE,
  dm_channel_id: null, mutual_guilds: [],
};
const { openProfile, close } = useProfileStore.getState();
afterEach(() => {
  cleanup();
  close();
});

it("clears the previous account's open profile on session reset", async () => {
  load.mockResolvedValueOnce(other);
  await openProfile(other.id);
  resetAllStores();
  expect(useProfileStore.getState()).toMatchObject({ userId: null, profile: null });
});

it("keeps an avatar update received while the card loads", async () => {
  load.mockResolvedValueOnce(other);
  const pending = openProfile(other.id);
  notify({ action: "user_updated", user_id: other.id, avatar_url: "/media/new" });
  await pending;
  expect(useProfileStore.getState().profile?.avatar_url).toBe("/media/new");
});

it("ignores a stale read after closing and reopening the same person", async () => {
  let finish!: () => void;
  load.mockReturnValueOnce(new Promise((resolve) => { finish = () => resolve(other); }));
  const first = openProfile(other.id);
  close();
  load.mockResolvedValueOnce({ ...other, friend_state: FriendState.FRIENDS });
  await openProfile(other.id);
  finish();
  await first;
  expect(useProfileStore.getState().profile?.friend_state).toBe(FriendState.FRIENDS);
});

it("a late friend request must not discard an unsaved bio on my card", async () => {
  let finish!: () => void;
  send.mockReturnValue(new Promise<void>((resolve) => { finish = resolve; }));
  load.mockResolvedValueOnce(other).mockResolvedValue({
    ...other, id: "me", friend_state: FriendState.SELF,
  });
  await openProfile(other.id);
  render(<MemoryRouter><ProfileCard /></MemoryRouter>);
  fireEvent.click(screen.getByText("Add friend"));
  fireEvent.keyDown(document, { key: "Escape" });
  await act(async () => openProfile("me"));
  fireEvent.click(screen.getByText("Add"));
  fireEvent.change(screen.getByRole("textbox"), { target: { value: "draft" } });
  await act(async () => finish());
  expect(screen.queryByDisplayValue("draft")).toBeTruthy();
});
